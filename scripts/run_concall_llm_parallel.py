"""Run concall_ai extract in parallel across N workers.

Each worker processes a slice of pending calls. Resumable: skips calls
already in concall_summary. Logs to logs/concall_llm_parallel.log.

Usage:
    python3 scripts/run_concall_llm_parallel.py --workers 2
    python3 scripts/run_concall_llm_parallel.py --workers 3 --limit 50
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
LOG = ROOT / "logs" / "concall_llm_parallel.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def pending_calls(db_path: Path) -> list[tuple[str, str]]:
    db = sqlite3.connect(str(db_path))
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
    db.close()
    return [(r[0], r[1]) for r in rows]


def worker(worker_id: int, calls: list[tuple[str, str]], db_path: Path,
          retries: int, timeout: int, sleep: float) -> tuple[int, int]:
    ok = 0
    failed = 0
    for index, (symbol, quarter) in enumerate(calls, 1):
        log(f"[W{worker_id}][{index}/{len(calls)}] {symbol} {quarter}")
        cmd = [
            sys.executable, "-u", "-m", "market_analytics.tools.concall_ai",
            "--database", str(db_path),
            "extract", "--symbol", symbol, "--quarter", quarter, "--apply",
        ]
        succeeded = False
        for attempt in range(1, retries + 2):
            try:
                result = subprocess.run(
                    cmd, cwd=ROOT, check=True, capture_output=True, text=True,
                    timeout=timeout,
                )
                tail = (result.stdout or "").strip().splitlines()
                summary = tail[-1] if tail else "done"
                log(f"[W{worker_id}]  OK: {summary}")
                ok += 1
                succeeded = True
                break
            except subprocess.TimeoutExpired:
                log(f"[W{worker_id}]  TIMEOUT (attempt {attempt}/{retries + 1}): {symbol} {quarter}")
            except subprocess.CalledProcessError as error:
                err = (error.stderr or "").strip().splitlines()
                log(f"[W{worker_id}]  FAIL (attempt {attempt}/{retries + 1}): {symbol} {quarter}: {err[-1] if err else error.returncode}")
        if not succeeded:
            log(f"[W{worker_id}]  GAVE UP: {symbol} {quarter}")
            failed += 1
        if sleep:
            time.sleep(sleep)
    return ok, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--workers", type=int, default=2, help="Number of parallel workers")
    parser.add_argument("--limit", type=int, help="Process only the first N pending calls")
    parser.add_argument("--sleep", type=float, default=0.0, help="Seconds to sleep between calls")
    parser.add_argument("--retries", type=int, default=2, help="Retries per call on timeout or failure")
    parser.add_argument("--timeout", type=int, default=900, help="Seconds per call before timeout")
    args = parser.parse_args()

    calls = pending_calls(args.database)
    if args.limit:
        calls = calls[: args.limit]
    log(f"Pending calls: {len(calls)}, workers: {args.workers}")
    if not calls:
        log("Nothing to do.")
        return 0

    # Split calls into worker slices.
    slices = [[] for _ in range(args.workers)]
    for i, call in enumerate(calls):
        slices[i % args.workers].append(call)

    import concurrent.futures

    total_ok = 0
    total_failed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = []
        for wid in range(args.workers):
            if not slices[wid]:
                continue
            futures.append(executor.submit(
                worker, wid + 1, slices[wid], args.database,
                args.retries, args.timeout, args.sleep,
            ))
        for future in concurrent.futures.as_completed(futures):
            ok, failed = future.result()
            total_ok += ok
            total_failed += failed

    log(f"Finished. OK={total_ok} FAILED={total_failed} TOTAL={len(calls)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
