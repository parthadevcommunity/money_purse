#!/usr/bin/env python3
"""Export saved Value ranks (without underlying financial metrics) for Pages."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "nse_stock_prices.sqlite3"
PUBLIC_DIR = ROOT / "docs" / "value-ranks"


def export_value_ranks() -> int:
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    if not DATABASE.is_file():
        raise SystemExit(f"Database not found: {DATABASE}")

    with sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True) as db:
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='value_factor_scores'"
        ).fetchone()
        snapshots: list[str] = []
        total_rows = 0
        if table:
            snapshots = [row[0] for row in db.execute(
                "SELECT DISTINCT snapshot_date FROM value_factor_scores "
                "WHERE value_rank IS NOT NULL ORDER BY snapshot_date DESC"
            )]
            for snapshot_date in snapshots:
                rows = db.execute(
                    "SELECT value_rank,symbol,sector,value_score,data_coverage,score_status "
                    "FROM value_factor_scores WHERE snapshot_date=? AND value_rank IS NOT NULL "
                    "ORDER BY value_rank,symbol",
                    (snapshot_date,),
                ).fetchall()
                payload = {
                    "snapshot_date": snapshot_date,
                    "rows": [{
                        "rank": rank,
                        "symbol": symbol,
                        "sector": sector,
                        "value_score": score,
                        "data_coverage": coverage,
                        "score_status": status,
                    } for rank, symbol, sector, score, coverage, status in rows],
                }
                target = PUBLIC_DIR / f"{snapshot_date}.json"
                target.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
                total_rows += len(rows)

    index = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "snapshot_dates": snapshots,
    }
    (PUBLIC_DIR / "index.json").write_text(
        json.dumps(index, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    print(f"Published {total_rows} Value rank row(s) across {len(snapshots)} snapshot(s).")
    return total_rows


if __name__ == "__main__":
    export_value_ranks()
