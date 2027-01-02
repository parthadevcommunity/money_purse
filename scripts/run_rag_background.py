"""Run concall RAG summaries in the background. Single worker, resumable.

Logs to logs/rag_background.log. Safe to restart: skips done pairs.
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
LOG = ROOT / "logs" / "rag_background.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def pending_pairs() -> list[tuple[str, str]]:
    for attempt in range(5):
        try:
            db = sqlite3.connect(str(DB), timeout=60)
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
        except sqlite3.OperationalError as e:
            log(f"DB lock, retry {attempt + 1}/5: {e}")
            time.sleep(5)
    return []


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    pairs = pending_pairs()
    if args.offset:
        pairs = pairs[args.offset:]
    if args.limit and args.limit > 0:
        pairs = pairs[:args.limit]
    log(f"Pending pairs: {len(pairs)} (offset={args.offset})")

    ok = 0
    failed = 0
    for index, (symbol, quarter) in enumerate(pairs, 1):
        log(f"[{index}/{len(pairs)}] {symbol} {quarter}")
        cmd = [
            sys.executable, "-u", "-m", "market_analytics.tools.concall_rag",
            "--database", str(DB),
            "summarize", "--symbol", symbol, "--quarter", quarter, "--apply",
        ]
        succeeded = False
        for attempt in range(1, 4):
            try:
                result = subprocess.run(
                    cmd, cwd=ROOT, capture_output=True, text=True,
                    timeout=600,
                )
                if result.returncode == 0:
                    tail = (result.stdout or "").strip().splitlines()
                    summary = tail[-1] if tail else "done"
                    log(f"  OK: {summary}")
                    ok += 1
                    succeeded = True
                    break
                else:
                    err = (result.stderr or "").strip().splitlines()
                    log(f"  FAIL (attempt {attempt}/3): {err[-1] if err else result.returncode}")
            except subprocess.TimeoutExpired:
                log(f"  TIMEOUT (attempt {attempt}/3): {symbol} {quarter}")
            except Exception as e:
                log(f"  ERROR (attempt {attempt}/3): {e}")
            time.sleep(3)
        if not succeeded:
            log(f"  GAVE UP: {symbol} {quarter}")
            failed += 1
        time.sleep(1)

    log(f"Done. OK={ok} FAIL={failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
EOF