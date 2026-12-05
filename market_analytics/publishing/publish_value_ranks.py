#!/usr/bin/env python3
"""Export Value ranks and selected financial metrics for GitHub Pages."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from market_analytics.publishing.publish_rank_history import SECTOR_INDEXES


from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
PUBLIC_DIR = ROOT / "docs" / "value-ranks"
MOMENTUM_DIR = ROOT / "docs" / "ranks"


def export_value_ranks() -> int:
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    if not DATABASE.is_file():
        raise SystemExit(f"Database not found: {DATABASE}")

    with sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True) as db:
        production_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='value_factor_scores'"
        ).fetchone()
        preview_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='value_provisional_rank_preview'"
        ).fetchone()
        snapshots: list[str] = []
        total_rows = 0
        publication_status = "production"
        if production_table:
            snapshots = [row[0] for row in db.execute(
                "SELECT DISTINCT snapshot_date FROM value_factor_scores "
                "WHERE value_rank IS NOT NULL ORDER BY snapshot_date DESC"
            )]
        if not snapshots and preview_table:
            publication_status = "provisional_review"
            snapshots = [row[0] for row in db.execute(
                "SELECT DISTINCT snapshot_date FROM value_provisional_rank_preview "
                "WHERE value_rank IS NOT NULL AND score_status='PROVISIONAL_REVIEW' "
                "ORDER BY snapshot_date DESC"
            )]
        for snapshot_date in snapshots:
            momentum_file = MOMENTUM_DIR / f"{snapshot_date}.json"
            market_caps: dict[str, str] = {}
            company_names = {symbol: company for symbol, company in db.execute(
                "SELECT symbol,company FROM value_stock_universe WHERE company IS NOT NULL"
            )}
            if momentum_file.is_file():
                momentum_rows = json.loads(momentum_file.read_text(encoding="utf-8")).get("rows", [])
                market_caps = {str(row.get("Stock", "")): str(row.get("Market_Cap", "Unclassified"))
                               for row in momentum_rows}
            if publication_status == "production":
                rows = db.execute(
                    "SELECT value_rank,symbol,sector,value_score,data_coverage,score_status,metrics_json "
                    "FROM value_factor_scores WHERE snapshot_date=? AND value_rank IS NOT NULL "
                    "ORDER BY value_rank,symbol",
                    (snapshot_date,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT value_rank,symbol,sector,value_score,data_coverage,score_status,metrics_json "
                    "FROM value_provisional_rank_preview WHERE snapshot_date=? "
                    "AND value_rank IS NOT NULL AND score_status='PROVISIONAL_REVIEW' "
                    "ORDER BY value_rank,symbol",
                    (snapshot_date,),
                ).fetchall()
            sector_momentum = {}
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='index_daily_prices'").fetchone():
                sectors = sorted({row[2] for row in rows if row[2] and row[2] != "Unclassified"})
                for sector in sectors:
                    ticker = SECTOR_INDEXES.get(sector)
                    if not ticker:
                        continue
                    closes = db.execute(
                        "SELECT trade_date,close FROM index_daily_prices "
                        "WHERE index_ticker=? AND trade_date<=? AND close IS NOT NULL "
                        "ORDER BY trade_date DESC LIMIT 2",
                        (ticker, snapshot_date),
                    ).fetchall()
                    if len(closes) >= 2 and closes[1][1]:
                        current_date, current_close = closes[0]
                        prior_date, prior_close = closes[1]
                        sector_momentum[sector] = {
                            "index": ticker,
                            "change_pct": round((current_close / prior_close - 1) * 100, 2),
                            "from_date": prior_date,
                            "to_date": current_date,
                        }
                    else:
                        sector_momentum[sector] = {
                            "index": ticker,
                            "change_pct": None,
                            "from_date": None,
                            "to_date": None,
                        }
            payload = {
                "snapshot_date": snapshot_date,
                "publication_status": publication_status,
                "sector_momentum": sector_momentum,
                "rows": [{
                    "rank": rank,
                    "symbol": symbol,
                    "company_name": company_names.get(symbol, ""),
                    "sector": sector,
                    "value_score": score,
                    "data_coverage": coverage,
                    "score_status": status,
                    "market_cap": market_caps.get(symbol, "Unclassified"),
                } | {
                    "pe": (json.loads(metrics_json or "{}").get("PE")
                           if "PE" in json.loads(metrics_json or "{}") else None),
                    "ev_ebitda": (json.loads(metrics_json or "{}").get("EV_EBITDA")
                                  if "EV_EBITDA" in json.loads(metrics_json or "{}") else None),
                } for rank, symbol, sector, score, coverage, status, metrics_json in rows],
            }
            target = PUBLIC_DIR / f"{snapshot_date}.json"
            target.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
            total_rows += len(rows)

    keep_files = {f"{snapshot_date}.json" for snapshot_date in snapshots}
    for stale_file in PUBLIC_DIR.glob("*.json"):
        if stale_file.name != "index.json" and stale_file.name not in keep_files:
            stale_file.unlink()

    index = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "publication_status": publication_status,
        "snapshot_dates": snapshots,
    }
    (PUBLIC_DIR / "index.json").write_text(
        json.dumps(index, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    print(f"Published {total_rows} Value rank row(s) across {len(snapshots)} snapshot(s).")
    return total_rows


if __name__ == "__main__":
    export_value_ranks()
