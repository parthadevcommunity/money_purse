#!/usr/bin/env python3
"""Run the scanner and publish ranks at the scheduled time on NSE trading days."""

from __future__ import annotations

import argparse
import fcntl
import json
from collections import deque
import os
import signal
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
REPORTS_DIR = ROOT / "reports"
RUN_LOCK_PATH = LOG_DIR / "daily_refresh_publish.lock"
RUN_STATUS_JSON = REPORTS_DIR / "run-status.json"
RUN_STATUS_HTML = REPORTS_DIR / "run-status.html"
RUN_HISTORY_JSON = REPORTS_DIR / "run-history.json"
RUN_HISTORY_LIMIT = 30
# One log file per day, so each run's output is easy to find.
_LOG_DATE = datetime.now(INDIA_TZ).date().isoformat()
OUT_LOG_PATH = LOG_DIR / f"daily_refresh_publish_{_LOG_DATE}.log"
ERR_LOG_PATH = LOG_DIR / f"daily_refresh_publish_{_LOG_DATE}_error.log"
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


HOLIDAY_CACHE_PATH = REPORTS_DIR / "nse_holidays_cache.json"


def _save_holiday_cache(holidays: dict[date, str]) -> None:
    """Save a successful holiday fetch to a local cache file."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    cache = {
        "fetched_at": datetime.now(INDIA_TZ).isoformat(),
        "holidays": {day.isoformat(): desc for day, desc in holidays.items()},
    }
    HOLIDAY_CACHE_PATH.write_text(
        json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _load_holiday_cache() -> dict[date, str] | None:
    """Load holidays from the local cache. Return None if missing or invalid."""
    if not HOLIDAY_CACHE_PATH.exists():
        return None
    try:
        cache = json.loads(HOLIDAY_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    raw = cache.get("holidays")
    if not isinstance(raw, dict) or not raw:
        return None
    holidays: dict[date, str] = {}
    for key, value in raw.items():
        try:
            holidays[date.fromisoformat(key)] = str(value)
        except ValueError:
            continue
    return holidays or None


def get_nse_cash_market_holidays() -> dict[date, str]:
    """Fetch the official NSE trading calendar and return Cash Market holidays.

    On success, save the result to a local cache file so a later network
    failure can fall back to it.
    """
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
    _save_holiday_cache(holidays)
    return holidays


def get_nse_cash_market_holidays_with_fallback() -> tuple[dict[date, str], bool]:
    """Return (holidays, used_cache). Try the network first; on failure use cache."""
    try:
        return get_nse_cash_market_holidays(), False
    except Exception:
        cached = _load_holiday_cache()
        if cached is not None:
            return cached, True
        raise


def latest_completed_market_date(now: datetime, holidays: dict[date, str]) -> date:
    """Return today's date after the equity close, otherwise the prior session."""
    candidate = now.date()
    if now.timetz().replace(tzinfo=None) < EQUITY_MARKET_CLOSE:
        candidate -= timedelta(days=1)
    while candidate.weekday() >= 5 or candidate in holidays:
        candidate -= timedelta(days=1)
    return candidate


def record_run_status(reset: bool = False, **updates) -> None:
    """Persist a small local run-status record and render a local HTML view."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    current: dict = {}
    if (not reset) and RUN_STATUS_JSON.exists():
        try:
            current = json.loads(RUN_STATUS_JSON.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}
    current.update(updates)
    RUN_STATUS_JSON.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Append to local history when a run finishes.
    history: list = []
    if RUN_HISTORY_JSON.exists():
        try:
            history = json.loads(RUN_HISTORY_JSON.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            history = []
    if not isinstance(history, list):
        history = []
    if "finished_at" in updates and current.get("status") != "check_only":
        history.append(dict(current))
        if len(history) > RUN_HISTORY_LIMIT:
            history = history[-RUN_HISTORY_LIMIT:]
        RUN_HISTORY_JSON.write_text(json.dumps(history, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Self-contained HTML so it opens directly from disk without a server.
    payload = json.dumps(current, ensure_ascii=False)
    history_payload = json.dumps(history, ensure_ascii=False)
    html = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Daily refresh run status</title>
<style>
body{font-family:system-ui,sans-serif;margin:2rem;color:#1f2937}
h1{font-size:1.4rem}
h2{font-size:1.1rem;margin-top:2rem}
table{border-collapse:collapse;margin-top:1rem;width:100%}
td,th{padding:.4rem .8rem;border:1px solid #d1d5db;text-align:left;font-size:.9rem}
th{background:#f3f4f6}
.status-running{color:#b45309;font-weight:600}
.status-success{color:#15803d;font-weight:600}
.status-failed{color:#b91c1c;font-weight:600}
.status-skipped{color:#6b7280;font-weight:600}
.status-completed_not_published{color:#7c3aed;font-weight:600}
.status-check_only{color:#6b7280;font-weight:600}
pre{background:#f9fafb;padding:1rem;border:1px solid #e5e7eb;overflow:auto}
.history{overflow-x:auto}
</style>
</head>
<body>
<h1>Daily refresh run status</h1>
<p>This file is updated by <code>daily_refresh_publish.py</code>. Last updated: <span id="updated"></span></p>
<table id="summary"></table>
<h2>Run history (last __LIMIT__)</h2>
<div class="history"><table id="history"><thead><tr><th>Date</th><th>Status</th><th>Started</th><th>Finished</th><th>Published</th><th>Exit</th><th>Reason</th></tr></thead><tbody></tbody></table></div>
<h2>Live log (tail)</h2>
<p>When served over HTTP, this section polls <code>logs/daily_refresh_publish.log</code> every 3 seconds. For local file access, start a server: <code>python3 -m http.server 8000</code> then open <code>http://localhost:8000/reports/run-status.html</code>.</p>
<pre id="logs">(no log data yet)</pre>
<h2>Raw record</h2>
<pre id="raw"></pre>
<script>
const data = __PAYLOAD__;
const history = __HISTORY__;
document.getElementById('raw').textContent = JSON.stringify(data, null, 2);
document.getElementById('updated').textContent = data.finished_at || data.started_at || '';
const rows = [
  ['Date', data.date],
  ['Status', data.status],
  ['Started', data.started_at],
  ['Finished', data.finished_at],
  ['Published', data.published],
  ['Exit code', data.exit_code],
  ['Expected market date', data.expected_market_date],
  ['Momentum snapshot', data.momentum_snapshot],
  ['Reason / note', data.reason],
];
const table = document.getElementById('summary');
for (const [k, v] of rows) {
  if (v === undefined || v === null || v === '') continue;
  const tr = document.createElement('tr');
  const th = document.createElement('th'); th.textContent = k;
  const td = document.createElement('td'); td.textContent = String(v);
  if (k === 'Status') td.className = 'status-' + String(v).toLowerCase();
  tr.append(th, td); table.append(tr);
}
const tbody = document.querySelector('#history tbody');
for (const run of [...history].reverse()) {
  const tr = document.createElement('tr');
  for (const key of ['date','status','started_at','finished_at','published','exit_code','reason']) {
    const td = document.createElement('td');
    const v = run[key];
    td.textContent = (v === undefined || v === null) ? '' : String(v);
    if (key === 'status' && v) td.className = 'status-' + String(v).toLowerCase();
    tr.append(td);
  }
  tbody.append(tr);
}

async function refreshLogs() {
  try {
    const res = await fetch('../logs/daily_refresh_publish.log', {cache: 'no-store'});
    if (!res.ok) return;
    const text = await res.text();
    const lines = text.split(/\r?\n/);
    const tail = lines.slice(-120).join('\n');
    const el = document.getElementById('logs');
    el.textContent = tail;
    el.scrollTop = el.scrollHeight;
  } catch (e) {
    // Likely opened via file://; polling is unavailable.
  }
}
refreshLogs();
setInterval(refreshLogs, 3000);
</script>
</body>
</html>
""".replace("__PAYLOAD__", payload).replace("__HISTORY__", history_payload).replace("__LIMIT__", str(RUN_HISTORY_LIMIT))
    html = html.replace("daily_refresh_publish.log", OUT_LOG_PATH.name)
    RUN_STATUS_HTML.write_text(html, encoding="utf-8")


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
        # Remove a stale lock file left by a crashed run.
        try:
            RUN_LOCK_PATH.unlink(missing_ok=True)
        except OSError:
            pass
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


def kill_running_refresh() -> int:
    """Stop a running daily refresh and its child processes."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    targets: set[int] = set()
    try:
        owner = RUN_LOCK_PATH.read_text(encoding="utf-8").strip()
        if owner:
            targets.add(int(owner.split()[0]))
    except (OSError, ValueError):
        pass
    try:
        found = subprocess.run(
            ["pgrep", "-f", "daily_refresh_publish.py|population_pipeline"],
            capture_output=True, text=True, check=False,
        ).stdout.splitlines()
        for line in found:
            pid_text = line.strip()
            if pid_text.isdigit():
                pid = int(pid_text)
                if pid != os.getpid():
                    targets.add(pid)
    except OSError:
        pass

    if not targets:
        print("No running daily refresh found.", flush=True)
        try:
            RUN_LOCK_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        return 0

    print(f"Stopping daily refresh PIDs: {sorted(targets)}", flush=True)
    for pid in targets:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(20):
        if not any(_process_alive(pid) for pid in targets):
            break
        time.sleep(0.5)
    for pid in targets:
        if _process_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    try:
        RUN_LOCK_PATH.unlink(missing_ok=True)
    except OSError:
        pass
    record_run_status(status="killed", reason="stopped by --kill",
                      finished_at=datetime.now(INDIA_TZ).isoformat(), exit_code=0)
    print("Daily refresh stopped.", flush=True)
    return 0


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


def _run_stage(label: str, cmd, log_rel: str, *, check: bool = True, cwd=None):
    """Run a command, tee output to a per-stage log and stdout.

    Preserves subprocess.run semantics: returns a CompletedProcess and
    raises CalledProcessError when check=True and the command fails.
    """
    import subprocess as _sp
    from pathlib import Path

    log_path = ROOT / log_rel
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if cwd is None:
        cwd = ROOT
    with open(log_path, "a", encoding="utf-8", buffering=1) as log_f:
        proc = _sp.Popen(
            cmd,
            cwd=str(cwd),
            stdout=_sp.PIPE,
            stderr=_sp.STDOUT,
            text=True,
            bufsize=1,
        )
        collected = []
        try:
            for line in iter(proc.stdout.readline, ""):
                collected.append(line)
                try:
                    log_f.write(line)
                    log_f.flush()
                except OSError:
                    pass
                try:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                except OSError:
                    pass
        finally:
            proc.wait()
        output = "".join(collected)
    if check and proc.returncode != 0:
        raise _sp.CalledProcessError(proc.returncode, cmd, output=output)
    return _sp.CompletedProcess(cmd, proc.returncode, stdout=output, stderr="")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-only", action="store_true",
        help="Check whether today is an NSE trading day without running the scanner.",
    )
    parser.add_argument(
        "--kill", action="store_true",
        help="Stop a daily refresh that is currently running (checks PID and kills it).",
    )
    args = parser.parse_args()

    if args.kill:
        return kill_running_refresh()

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
    if run_guard is not None:
        record_run_status(reset=True, started_at=now.isoformat(), pid=os.getpid(), status="running", date=today.isoformat())
    if today.weekday() >= 5:
        record_run_status(status="skipped", reason="weekend", finished_at=now.isoformat(), exit_code=0)
        print(f"Skipping {today}: weekend.", flush=True)
        return 0

    used_cache = False
    try:
        holidays, used_cache = get_nse_cash_market_holidays_with_fallback()
    except Exception as error:
        # Fail closed so the job never publishes a same-day snapshot on an
        # unverified exchange holiday.
        record_run_status(status="failed", reason=f"holiday calendar: {type(error).__name__}: {error}",
                          finished_at=datetime.now(INDIA_TZ).isoformat(), exit_code=2)
        print(
            f"Skipping {today}: could not verify the NSE holiday calendar; "
            f"scanner and publisher were not run. {type(error).__name__}: {error}",
            flush=True,
        )
        return 2

    if used_cache:
        print(f"WARNING: NSE holiday calendar network failed; using cached list "
              f"from {HOLIDAY_CACHE_PATH}.", flush=True)

    if not any(day.year == today.year for day in holidays):
        record_run_status(status="failed", reason=f"no NSE holiday list for {today.year}",
                          finished_at=datetime.now(INDIA_TZ).isoformat(), exit_code=2)
        print(
            f"Skipping {today}: NSE has not published a Cash Market holiday list for {today.year}; "
            "update the holiday source before relying on the scheduled run.",
            flush=True,
        )
        return 2

    if today in holidays:
        record_run_status(status="skipped", reason=f"NSE market holiday: {holidays[today]}",
                          finished_at=datetime.now(INDIA_TZ).isoformat(), exit_code=0)
        print(f"Skipping {today}: NSE market holiday ({holidays[today]}).", flush=True)
        return 0
    print(f"{today} is an NSE Cash Market trading day.", flush=True)
    if args.check_only:
        record_run_status(status="check_only", reason="check only, no run", finished_at=now.isoformat(), exit_code=0)
        print("Check only: scanner and publisher were not run.", flush=True)
        return 0

    expected_market_date = latest_completed_market_date(now, holidays)
    record_run_status(expected_market_date=expected_market_date.isoformat())
    try:
        _run_stage("Momentum scanner", [sys.executable, str(ROOT / "new_code_transcipt_load_only.py")],
                   "logs/pipeline-daily-momentum-scan.log", check=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Momentum scanner failed ({error}); continuing with the Value refresh.", flush=True)

    # The scanner seeds market-cap bands from the dated AMFI reference, which
    # leaves newly listed and unsymbolled companies unclassified. Fill those in
    # before the publishers read the table so the pages do not show
    # "Unclassified" for symbols that do have a market cap.
    try:
        from market_analytics.market_cap_backfill import backfill_market_cap_categories

        backfill = backfill_market_cap_categories()
        try:
            (ROOT / "logs" / "pipeline-daily-marketcap.log").parent.mkdir(parents=True, exist_ok=True)
            with open(ROOT / "logs" / "pipeline-daily-marketcap.log", "a", encoding="utf-8") as _lf:
                _lf.write(f"Market-cap backfill: {backfill}\n")
        except OSError:
            pass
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

    # Pause parallel LLM workers (concall_ai extract) so the Value pipeline
    # can get the DB lock without waiting.
    paused_llm_pids: list[int] = []
    try:
        import signal
        result = subprocess.run(
            ["pgrep", "-f", "concall_ai.*extract"],
            capture_output=True, text=True,
        )
        for line in result.stdout.strip().splitlines():
            try:
                pid = int(line.strip().split()[0])
                if pid != os.getpid():
                    os.kill(pid, signal.SIGSTOP)
                    paused_llm_pids.append(pid)
            except (ValueError, ProcessLookupError, PermissionError):
                pass
        if paused_llm_pids:
            print(f"Paused {len(paused_llm_pids)} LLM worker(s) for value pipeline.", flush=True)
    except (OSError, FileNotFoundError):
        pass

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
    # Retry the Value pipeline a few times if another writer holds the DB lock.
    for attempt in range(4):
        try:
            _run_stage("Value pipeline", value_command, "logs/pipeline-daily-value.log", check=True)
            break
        except subprocess.CalledProcessError as error:
            combined = ((error.stdout or "") + (error.stderr or "")).lower()
            if "locked" not in combined:
                if error.stdout:
                    print(error.stdout, flush=True)
                raise
            if attempt == 3:
                if error.stdout:
                    print(error.stdout, flush=True)
                raise
            # Wait longer on each retry. The value pipeline can hold the DB
            # for a long time, so the wait may exceed one hour in total.
            wait = 600 * (attempt + 1)
            print(
                f"Value pipeline failed (database locked); "
                f"waiting {wait}s for the other writer to finish "
                f"(retry {attempt + 2}/4).",
                flush=True,
            )
            time.sleep(wait)

    # Resume paused LLM workers.
    if paused_llm_pids:
        import signal
        for pid in paused_llm_pids:
            try:
                os.kill(pid, signal.SIGCONT)
            except (ProcessLookupError, PermissionError):
                pass
        print(f"Resumed {len(paused_llm_pids)} LLM worker(s).", flush=True)

    # Promote verified Value preview rows for the latest price date. Without
    # this step, new Value snapshots stay in the preview table and never reach
    # the published value ranks.
    promote_command = [
        sys.executable,
        "-u",
        "-m",
        "market_analytics.value.promote_value_rows",
        "--apply",
    ]
    if latest_value_price_date:
        promote_command.extend(("--snapshot", latest_value_price_date))
    _run_stage("Promote value rows", promote_command, "logs/pipeline-daily-value-promote.log", check=True)
    print("Value preview rows promoted for publication.", flush=True)

    # Refresh Growth inputs (Yahoo fundamentals) only when stale. --max-age-days
    # skips symbols whose cached snapshot is still fresh, so no network fetch
    # happens when data is already present.
    try:
        _run_stage("Growth inputs", [sys.executable, "-u", "-m", "market_analytics.yahoo_fundamentals", "--max-age-days", "7"],
                   "logs/pipeline-daily-growth-inputs.log", check=True)
        print("Growth inputs refreshed (stale only).", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Growth input refresh failed ({error}); continuing with cached data.", flush=True)

    _run_stage("Growth ranking", [sys.executable, "-u", str(ROOT / "growth_ranking.py")],
               "logs/pipeline-daily-growth-rank.log", check=True)

    # Download FII holdings (best-effort; NSE XBRL filings may not be available).
    try:
        _run_stage("FII holdings", [sys.executable, "-u", str(ROOT / "market_analytics" / "momentum" / "download_fii_holdings.py")],
                   "logs/pipeline-daily-fii.log", check=False)
        print("FII holdings download attempted.", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"FII holdings download failed ({error}); continuing.", flush=True)

    # Regenerate momentum signals (Buy/Sell/Hold) from the latest price data.
    try:
        _run_stage("Momentum signals", [sys.executable, "-u", str(ROOT / "market_analytics" / "momentum" / "generate_signals.py")],
                   "logs/pipeline-daily-signals.log", check=True)
        print("Momentum signals regenerated.", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Momentum signals generation failed ({error}); continuing.", flush=True)

    # Regenerate breakout stocks snapshot for the published page.
    try:
        _run_stage("Breakout stocks", [sys.executable, "-u", "-m", "market_analytics.publishing.publish_breakout_stocks"],
                   "logs/pipeline-daily-breakout.log", check=True)
        print("Breakout stocks snapshot regenerated.", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Breakout stocks regeneration failed ({error}); continuing.", flush=True)

    # Regenerate 52-week high snapshot for the published page.
    try:
        _run_stage("52-week high", [sys.executable, "-u", "-m", "market_analytics.publishing.publish_52w_high"],
                   "logs/pipeline-daily-52wh.log", check=True)
        print("52-week high snapshot regenerated.", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"52-week high regeneration failed ({error}); continuing.", flush=True)

    # Fetch concall transcripts triggered by new concall schedule announcements.
    try:
        _run_stage("Concall fetch from news", [sys.executable, "-u", str(ROOT / "scripts" / "fetch_concalls_from_news.py")],
                   "logs/pipeline-daily-concall-fetch.log", check=True)
        print("Concall fetch from news completed.", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Concall fetch from news failed ({error}); continuing.", flush=True)

    _step_logs = {
        "Search index": "logs/pipeline-daily-search-index.log",
        "News tags": "logs/pipeline-daily-news-tags.log",
        "Data quality": "logs/pipeline-daily-data-quality.log",
        "Data manifest": "logs/pipeline-daily-manifest.log",
        "News alerts": "logs/pipeline-daily-news-alerts.log",
    }
    # Refresh the data quality table, the data manifest, and the alert log.
    for label, command in (
        (
            "Search index",
            [sys.executable, "-u", "-m", "market_analytics.tools.nse_search_index",
             "--rebuild"],
        ),
        (
            "News tags",
            [sys.executable, "-u", "-m", "market_analytics.tools.news_schema",
             "--retag"],
        ),
        (
            "Data quality",
            [sys.executable, "-u", "-m", "market_analytics.tools.quality_views",
             "--views", "--refresh"],
        ),
        (
            "Data manifest",
            [sys.executable, "-u", "-m", "market_analytics.tools.data_manifest"],
        ),
        (
            "News alerts",
            [sys.executable, "-u", "-m", "market_analytics.tools.news_alerts",
             "--write", "--deliver"],
        ),
    ):
        try:
            _run_stage(label, command, _step_logs.get(label, f"logs/pipeline-daily-{label.lower().replace(' ', '-')}.log"), check=True)
            print(f"{label} updated.", flush=True)
        except (subprocess.CalledProcessError, OSError) as error:
            print(f"{label} failed ({error}); continuing.", flush=True)

    if snapshot != expected_market_date.isoformat() or latest_price_date != expected_market_date.isoformat():
        record_run_status(status="completed_not_published", reason="momentum snapshot mismatch",
                          momentum_snapshot=snapshot, latest_price_date=latest_price_date,
                          published=False, finished_at=datetime.now(INDIA_TZ).isoformat(), exit_code=3)
        print(
            f"Value and Growth refresh completed for price date {latest_value_price_date or 'unavailable'}. "
            f"Not publishing: latest Momentum snapshot is {snapshot or 'missing'} and "
            f"latest price date in it is {latest_price_date or 'missing'}; "
            f"expected latest completed NSE session {expected_market_date}.",
            flush=True,
        )
        return 3
    _run_stage("Publish ranks", [str(ROOT / "scripts" / "publish_ranks.sh")], "logs/pipeline-daily-publish.log", check=True)
    record_run_status(status="success", published=True, momentum_snapshot=snapshot,
                      finished_at=datetime.now(INDIA_TZ).isoformat(), exit_code=0)
    print("Daily refresh and GitHub Pages publish completed.", flush=True)
    return 0


if __name__ == "__main__":
    # Quick commands: run directly so output stays visible.
    if any(flag in sys.argv for flag in ("--help", "-h", "--kill", "--check-only")):
        raise SystemExit(main())
    # Mirror all console output (including subprocess output) to a log file so
    # the local UI can tail it, regardless of how the process was launched.
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    import os as _os
    import threading as _threading
    _orig_stdout = _os.dup(1)
    _orig_stderr = _os.dup(2)
    _read_fd, _write_fd = _os.pipe()
    _os.dup2(_write_fd, 1)
    _os.dup2(_write_fd, 2)
    _os.close(_write_fd)

    def _mirror_output() -> None:
        with _os.fdopen(_read_fd, "rb", buffering=0) as source, \
             open(OUT_LOG_PATH, "ab", buffering=0) as log_file:
            while True:
                chunk = source.read(4096)
                if not chunk:
                    break
                _os.write(_orig_stdout, chunk)
                log_file.write(chunk)
                log_file.flush()

    _threading.Thread(target=_mirror_output, daemon=True).start()
    try:
        raise SystemExit(main())
    except Exception as error:  # noqa: BLE001 - keep a local record of unexpected failures
        # Remove the run lock file so a crashed run does not leave a stale owner.
        try:
            RUN_LOCK_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        record_run_status(status="failed", reason=f"{type(error).__name__}: {error}",
                          finished_at=datetime.now(INDIA_TZ).isoformat(), exit_code=1)
        raise
