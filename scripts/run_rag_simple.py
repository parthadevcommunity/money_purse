"""Run concall RAG summaries directly (no subprocess). Resumable."""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DB = ROOT / "nse_stock_prices.sqlite3"
LOG = ROOT / "logs" / "rag_simple.log"

from market_analytics.tools.concall_rag import ensure_schema, summarize_company, DEFAULT_CHAT_MODEL


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def pending_pairs() -> list[tuple[str, str]]:
    db = sqlite3.connect(str(DB), timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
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
        succeeded = False
        for attempt in range(1, 4):
            try:
                result = summarize_company(
                    database=DB,
                    symbol=symbol,
                    quarter_end=quarter,
                    model=DEFAULT_CHAT_MODEL,
                    apply=True,
                )
                if result.get("error"):
                    log(f"  FAIL (attempt {attempt}/3): {result['error']}")
                else:
                    ok += 1
                    log(f"  OK: chunks={result['chunk_count']} points={len(result['points'])}")
                    succeeded = True
                    break
            except Exception as exc:
                log(f"  ERROR (attempt {attempt}/3): {exc}")
            time.sleep(3)
        if not succeeded:
            failed += 1
            log(f"  GAVE UP: {symbol} {quarter}")
        time.sleep(1)

    log(f"Done. OK={ok} FAIL={failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
EOF