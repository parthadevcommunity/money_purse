"""Run the news tagging pipeline for all news tables.

Steps:
1. Rebuild the NSE search index (nse_search_index).
2. Retag rows that have no symbols yet.
3. Print untagged counts before and after.

Resumable: retag only touches rows where symbols IS NULL or empty, so
re-running is safe.
"""
from __future__ import annotations

import argparse
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "nse_stock_prices.sqlite3"
LOG = ROOT / "logs" / "news_tag_all.log"


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def untagged_counts(db: sqlite3.Connection) -> dict[str, int]:
    result: dict[str, int] = {}
    for table in ("trendlyne_news", "twitter_news", "telegram_news"):
        try:
            total = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            untagged = db.execute(
                f"SELECT COUNT(*) FROM {table} WHERE symbols IS NULL OR trim(symbols)=''"
            ).fetchone()[0]
            result[table] = untagged
            log(f"  {table}: {untagged}/{total} untagged")
        except sqlite3.Error as error:
            log(f"  {table}: error {error}")
            result[table] = -1
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--skip-index", action="store_true",
                        help="Do not rebuild the search index")
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database))
    log("Untagged counts BEFORE:")
    before = untagged_counts(db)
    db.close()

    if not args.skip_index:
        log("Rebuilding NSE search index...")
        try:
            result = subprocess.run(
                [sys.executable, "-u", "-m", "market_analytics.tools.nse_search_index",
                 "--database", str(args.database)],
                cwd=ROOT, check=True, capture_output=True, text=True, timeout=600,
            )
            tail = (result.stdout or "").strip().splitlines()
            log(f"  index: {tail[-1] if tail else 'done'}")
        except Exception as error:  # noqa: BLE001
            log(f"  index FAILED: {error}")

    log("Retagging untagged rows...")
    try:
        result = subprocess.run(
            [sys.executable, "-u", "-m", "market_analytics.tools.news_schema",
             "--database", str(args.database), "--retag"],
            cwd=ROOT, check=True, capture_output=True, text=True, timeout=600,
        )
        tail = (result.stdout or "").strip().splitlines()
        log(f"  retag: {tail[-1] if tail else 'done'}")
    except Exception as error:  # noqa: BLE001
        log(f"  retag FAILED: {error}")

    db = sqlite3.connect(str(args.database))
    log("Untagged counts AFTER:")
    after = untagged_counts(db)
    db.close()

    improved = any(after.get(t, 0) < before.get(t, 0) for t in before)
    log(f"Finished. Improved={improved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
