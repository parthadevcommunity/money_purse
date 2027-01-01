"""Build per-company map-reduce summaries for all concall chunks.

Resumable: skips (symbol, quarter_end) already in concall_rag_summary.
Logs to logs/concall_rag_summary_all.log.
"""
from __future__ import annotations

import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_analytics.tools.concall_rag import (
    DEFAULT_CHAT_MODEL,
    DEFAULT_DATABASE,
    ensure_schema,
    summarize_company,
)

LOG = ROOT / "logs" / "concall_rag_summary_all.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def pending_pairs(db_path: Path) -> list[tuple[str, str]]:
    db = sqlite3.connect(str(db_path), timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    rows = db.execute(
        "SELECT DISTINCT symbol, quarter_end FROM concall_chunks "
        "ORDER BY symbol, quarter_end"
    ).fetchall()
    done = {
        (r["symbol"], r["quarter_end"])
        for r in db.execute(
            "SELECT symbol, quarter_end FROM concall_rag_summary"
        ).fetchall()
    }
    db.close()
    return [(r["symbol"], r["quarter_end"]) for r in rows
            if (r["symbol"], r["quarter_end"]) not in done]


def main() -> int:
    db_path = Path(DEFAULT_DATABASE)
    pairs = pending_pairs(db_path)
    log(f"Pending summaries: {len(pairs)}")
    ok = 0
    failed = 0
    for index, (symbol, quarter_end) in enumerate(pairs, start=1):
        log(f"[{index}/{len(pairs)}] {symbol} {quarter_end}")
        succeeded = False
        for attempt in range(1, 4):
            try:
                result = summarize_company(
                    database=db_path,
                    symbol=symbol,
                    quarter_end=quarter_end,
                    model=DEFAULT_CHAT_MODEL,
                    apply=True,
                )
            except Exception as exc:  # noqa: BLE001
                log(f"  ERROR (attempt {attempt}/3): {exc}")
                continue
            if result.get("error"):
                log(f"  FAIL (attempt {attempt}/3): {result['error']}")
            else:
                ok += 1
                log(f"  OK: chunks={result['chunk_count']} points={len(result['points'])}")
                succeeded = True
                break
        if not succeeded:
            failed += 1
            log(f"  GAVE UP: {symbol} {quarter_end}")
        time.sleep(0.5)
    log(f"Done. OK={ok} FAIL={failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
