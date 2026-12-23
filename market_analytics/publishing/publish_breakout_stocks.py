#!/usr/bin/env python3
"""Export breakout stocks as static JSON for GitHub Pages."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from market_analytics import PROJECT_ROOT
from market_analytics.momentum.breakout_stocks import find_breakouts

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
OUTPUT_JSON = ROOT / "docs" / "breakout.json"
LOOKBACKS = (1, 2, 3, 5, 10)


def export_breakouts() -> int:
    if not DATABASE.is_file():
        raise SystemExit(f"Database not found: {DATABASE}")
    lookbacks: dict[str, list[dict]] = {}
    total = 0
    for years in LOOKBACKS:
        rows = find_breakouts(
            DATABASE,
            lookback_years=years,
            require_volume_spike=False,
            require_prior_consolidation=False,
            limit=100,
        )
        # Keep the published payload to the fields the page reads.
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
                    "prior_high": row.get("prior_high"),
                    "prior_high_date": row.get("prior_high_date"),
                    "years_since_high": row.get("years_since_high"),
                    "breakout_pct": row.get("breakout_pct"),
                    "volume": row.get("volume"),
                    "avg_volume_20": row.get("avg_volume_20"),
                    "volume_ratio": row.get("volume_ratio"),
                    "lookback_years": row.get("lookback_years", years),
                }
            )
        lookbacks[str(years)] = cleaned
        total += len(cleaned)
        print(f"Lookback {years} years: {len(cleaned)} breakouts.")
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "lookbacks": lookbacks,
    }
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.write_text(
        json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(f"Exported {total} breakout rows to {OUTPUT_JSON}.")
    return total


def main() -> None:
    export_breakouts()


if __name__ == "__main__":
    main()