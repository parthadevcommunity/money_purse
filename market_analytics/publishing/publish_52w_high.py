#!/usr/bin/env python3
"""Export stocks near their 52-week high as static JSON for GitHub Pages."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from market_analytics import PROJECT_ROOT
from market_analytics.momentum.fifty_two_week_high import find_52w_highs

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
OUTPUT_JSON = ROOT / "docs" / "52-week-high.json"


def export_52w_high() -> int:
    if not DATABASE.is_file():
        raise SystemExit(f"Database not found: {DATABASE}")
    rows = find_52w_highs(DATABASE, max_gap_pct=20.0, limit=500)
    cleaned = []
    for row in rows:
        cleaned.append(
            {
                "symbol": row["symbol"],
                "company": row.get("company", ""),
                "sector": row.get("sector", ""),
                "market_cap": row.get("market_cap", ""),
                "last_date": row.get("last_date"),
                "close": row.get("close"),
                "high_52w": row.get("high_52w"),
                "gap_pct": row.get("gap_pct"),
                "volume": row.get("volume"),
                "avg_volume_20": row.get("avg_volume_20"),
                "volume_ratio": row.get("volume_ratio"),
            }
        )
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rows": cleaned,
    }
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.write_text(
        json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(f"Exported {len(cleaned)} rows to {OUTPUT_JSON}.")
    return len(cleaned)


def main() -> None:
    export_52w_high()


if __name__ == "__main__":
    main()