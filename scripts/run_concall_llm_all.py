"""Run concall_ai extract for every transcript that has no summary yet.

Resumable: it skips calls that already have a row in concall_summary.
Logs progress to logs/concall_llm_all.log.
"""
from __future__ import annotations

import argparse
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "nse_stock_prices.sqlite3"
LOG = ROOT / "logs" / "concall_llm_all.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def pending_calls(db: sqlite3.Connection) -> list[tuple[str, str]]:
    rows = db.execute(
        """
        SELECT DISTINCT t.symbol, t.quarter_end
        FROM concall_transcripts t
        LEFT JOIN concall_summary s
          ON s.symbol = t.symbol AND s.quarter_end = t.quarter_end
        WHERE s.symbol IS NULL
        ORDER BY t.symbol, t.quarter_end
        """
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--limit", type=int, help="Process only the first N pending calls")
    parser.add_argument("--sleep", type=float, default=0.0, help="Seconds to sleep between calls")
    parser.add_argument("--retries", type=int, default=2, help="Retries per call on timeout or failure")
    parser.add_argument("--timeout", type=int, default=900, help="Seconds per call before timeout")
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database))
    calls = pending_calls(db)
    db.close()
    if args.limit:
        calls = calls[: args.limit]
    log(f"Pending calls: {len(calls)}")
    if not calls:
        log("Nothing to do.")
        return 0

    ok = 0
    failed = 0
    for index, (symbol, quarter) in enumerate(calls, 1):
        log(f"[{index}/{len(calls)}] {symbol} {quarter}")
        cmd = [
            sys.executable, "-u", "-m", "market_analytics.tools.concall_ai",
            "--database", str(args.database),
            "extract", "--symbol", symbol, "--quarter", quarter, "--apply",
        ]
        succeeded = False
        for attempt in range(1, args.retries + 2):
            try:
                result = subprocess.run(
                    cmd, cwd=ROOT, check=True, capture_output=True, text=True,
                    timeout=args.timeout,
                )
                tail = (result.stdout or "").strip().splitlines()
                summary = tail[-1] if tail else "done"
                log(f"  OK: {summary}")
                ok += 1
                succeeded = True
                break
            except subprocess.TimeoutExpired:
                log(f"  TIMEOUT (attempt {attempt}/{args.retries + 1}): {symbol} {quarter}")
            except subprocess.CalledProcessError as error:
                err = (error.stderr or "").strip().splitlines()
                log(f"  FAIL (attempt {attempt}/{args.retries + 1}): {symbol} {quarter}: {err[-1] if err else error.returncode}")
        if not succeeded:
            log(f"  GAVE UP: {symbol} {quarter}")
            failed += 1
        if args.sleep:
            time.sleep(args.sleep)
    log(f"Finished. OK={ok} FAILED={failed} TOTAL={len(calls)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
