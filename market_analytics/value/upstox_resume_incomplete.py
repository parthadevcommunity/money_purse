#!/usr/bin/env python3
"""Resume incomplete Upstox fundamentals records for the current inventory.

This targets the latest Upstox history snapshot and skips payloads that already
contain all required ranking endpoints. Competitors are excluded by default;
use --include-competitors when peer-company data is also needed.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from market_analytics.value.upstox_loader import (
    DATABASE,
    DEFAULT_REQUEST_GAP_SECONDS,
    _payload_is_complete,
    refresh,
)


def incomplete_symbols(database: Path, snapshot: str | None,
                       include_competitors: bool) -> tuple[str | None, set[str]]:
    with sqlite3.connect(database, timeout=60) as db:
        if snapshot is None:
            snapshot = db.execute(
                "SELECT MAX(snapshot_date) FROM upstox_fundamentals_history"
            ).fetchone()[0]
        if snapshot is None:
            return None, set()
        rows = db.execute(
            "SELECT symbol,raw_payload_json FROM upstox_fundamentals_history "
            "WHERE snapshot_date=?", (snapshot,),
        ).fetchall()
    symbols = {
        symbol for symbol, payload in rows
        if not _payload_is_complete(payload, include_competitors=include_competitors)
    }
    return snapshot, symbols


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--snapshot", help="Upstox history date to inspect; defaults to latest")
    parser.add_argument("--request-gap", type=float, default=DEFAULT_REQUEST_GAP_SECONDS)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--include-competitors", action="store_true",
                        help="Require and fetch the optional competitors endpoint")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the target count without making API calls")
    args = parser.parse_args()

    snapshot, symbols = incomplete_symbols(args.db, args.snapshot, args.include_competitors)
    print(f"[resume] snapshot={snapshot}; incomplete_symbols={len(symbols)}; "
          f"competitors={'included' if args.include_competitors else 'skipped'}", flush=True)
    if args.dry_run:
        print("[resume] sample symbols:", ", ".join(sorted(symbols)[:20]), flush=True)
        return
    if not symbols:
        print("[resume] no incomplete Upstox payloads found", flush=True)
        return

    result = refresh(
        args.db,
        minimum_gap=args.request_gap,
        workers=args.workers,
        resume=True,
        only_symbols=symbols,
        include_competitors=args.include_competitors,
    )
    print("[resume] Upstox refresh finished:", json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
