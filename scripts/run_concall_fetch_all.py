"""Run concalls fetch (NSE PDFs + YouTube fallback) for every symbol that
has missing concall transcripts.

Resumable: it skips symbols that already have at least ``--quarters``
distinct quarter_end rows in ``concall_transcripts``.

Logs progress to logs/concall_fetch_all.log.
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
LOG = ROOT / "logs" / "concall_fetch_all.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def symbols_for_source(db: sqlite3.Connection, source: str) -> list[str]:
    if source == "universe":
        rows = db.execute(
            "SELECT DISTINCT symbol FROM value_stock_universe ORDER BY symbol"
        ).fetchall()
    elif source == "index":
        rows = db.execute(
            "SELECT DISTINCT symbol FROM index_constituents ORDER BY symbol"
        ).fetchall()
    elif source == "existing":
        rows = db.execute(
            "SELECT DISTINCT symbol FROM concall_transcripts ORDER BY symbol"
        ).fetchall()
    else:
        raise ValueError(f"unknown source: {source}")
    return [r[0] for r in rows]


def covered_count(db: sqlite3.Connection, symbol: str) -> int:
    return db.execute(
        "SELECT COUNT(DISTINCT quarter_end) FROM concall_transcripts WHERE symbol=?",
        (symbol.upper(),),
    ).fetchone()[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--quarters", type=int, default=8)
    parser.add_argument("--source", choices=["universe", "index", "existing"],
                        default="index")
    parser.add_argument("--symbols", nargs="*", help="Override symbol list")
    parser.add_argument("--limit", type=int, help="Process only first N symbols")
    parser.add_argument("--sleep", type=float, default=2.0)
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database))
    if args.symbols:
        symbols = [s.upper() for s in args.symbols]
    else:
        symbols = symbols_for_source(db, args.source)
    db.close()

    if args.limit:
        symbols = symbols[: args.limit]

    log(f"Symbols to consider: {len(symbols)} (source={args.source}, quarters={args.quarters})")
    ok = 0
    skipped = 0
    failed = 0
    for index, symbol in enumerate(symbols, 1):
        db = sqlite3.connect(str(args.database))
        have = covered_count(db, symbol)
        db.close()
        if have >= args.quarters:
            skipped += 1
            log(f"[{index}/{len(symbols)}] SKIP {symbol} (already {have} quarters)")
            continue
        log(f"[{index}/{len(symbols)}] {symbol} (have {have}/{args.quarters})")
        cmd = [
            sys.executable, "-u", "-m", "market_analytics.tools.concalls",
            "--database", str(args.database),
            "run", "--symbols", symbol, "--quarters", str(args.quarters), "--apply",
        ]
        try:
            result = subprocess.run(
                cmd, cwd=ROOT, check=True, capture_output=True, text=True,
                timeout=600,
            )
            tail = (result.stdout or "").strip().splitlines()
            summary = tail[-1] if tail else "done"
            log(f"  OK: {summary}")
            ok += 1
        except subprocess.TimeoutExpired:
            log(f"  TIMEOUT: {symbol}")
            failed += 1
        except subprocess.CalledProcessError as error:
            err = (error.stderr or "").strip().splitlines()
            log(f"  FAIL: {symbol}: {err[-1] if err else error.returncode}")
            failed += 1
        if args.sleep:
            time.sleep(args.sleep)
    log(f"Finished. OK={ok} SKIPPED={skipped} FAILED={failed} TOTAL={len(symbols)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
