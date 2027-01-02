"""Run concall RAG summaries in parallel across N workers.

Each worker processes a slice of pending (symbol, quarter_end) pairs.
Resumable: skips pairs already in concall_rag_summary.
Logs to logs/concall_rag_summary_parallel.log.

Usage:
    python3 scripts/run_concall_rag_summary_parallel.py --workers 2
    python3 scripts/run_concall_rag_summary_parallel.py --workers 3 --limit 50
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
LOG = ROOT / "logs" / "concall_rag_summary_parallel.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def pending_pairs(db_path: Path) -> list[tuple[str, str]]:
    db = sqlite3.connect(str(db_path), timeout=60)
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT DISTINCT symbol, quarter_end FROM concall_chunks ORDER BY symbol, quarter_end"
    ).fetchall()
    done = {
        (r["symbol"], r["quarter_end"])
        for r in db.execute("SELECT symbol, quarter_end FROM concall_rag_summary").fetchall()
    }
    db.close()
    return [(r["symbol"], r["quarter_end"]) for r in rows
            if (r["symbol"], r["quarter_end"]) not in done]


def worker(worker_id: int, pairs: list[tuple[str, str]], db_path: Path,
          retries: int, sleep: float) -> tuple[int, int]:
    ok = 0
    failed = 0
    for index, (symbol, quarter) in enumerate(pairs, 1):
        log(f"[W{worker_id}][{index}/{len(pairs)}] {symbol} {quarter}")
        cmd = [
            sys.executable, "-u", "-m", "market_analytics.tools.concall_rag",
            "--database", str(db_path),
            "summarize", "--symbol", symbol, "--quarter", quarter, "--apply",
        ]
        succeeded = False
        for attempt in range(1, retries + 2):
            try:
                result = subprocess.run(
                    cmd, cwd=ROOT, check=True, capture_output=True, text=True,
                    timeout=300,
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
        time.sleep(sleep)
    log(f"[W{worker_id}] Done. OK={ok} FAIL={failed}")
    return ok, failed


def main() -> int:
    parser = argparse.ArgumentParser(description="Run concall RAG summaries in parallel")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--sleep", type=float, default=0.5)
    args = parser.parse_args()

    pairs = pending_pairs(DB)
    if args.limit and args.limit > 0:
        pairs = pairs[:args.limit]
    log(f"Pending pairs: {len(pairs)} across {args.workers} workers")

    if not pairs:
        log("Nothing to do.")
        return 0

    # Split across workers
    chunks = [[] for _ in range(args.workers)]
    for i, pair in enumerate(pairs):
        chunks[i % args.workers].append(pair)

    import concurrent.futures
    total_ok = 0
    total_failed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = []
        for wid in range(args.workers):
            if chunks[wid]:
                f = executor.submit(worker, wid + 1, chunks[wid], DB, args.retries, args.sleep)
                futures.append(f)
        for f in concurrent.futures.as_completed(futures):
            ok, failed = f.result()
            total_ok += ok
            total_failed += failed

    log(f"ALL DONE. OK={total_ok} FAIL={total_failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())