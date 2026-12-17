#!/usr/bin/env python3
"""Export Value ranks and selected financial metrics for GitHub Pages."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from market_analytics.publishing.publish_rank_history import SECTOR_INDEXES, select_snapshots


from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
PUBLIC_DIR = ROOT / "docs" / "value-ranks"


def export_value_ranks(*, snapshot_dates: list[str] | None = None,
                       symbols: list[str] | None = None) -> int:
    """Publish Value ranks; optionally limit to dates and/or republish symbols."""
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
        symbol_filter = {item.strip().upper() for item in symbols} if symbols else None
        selected_snapshots = select_snapshots(snapshots, snapshot_dates)
        for snapshot_date in selected_snapshots:
            # Read the shared classification table rather than the Momentum
            # snapshot: symbols without a Momentum rank (short history, illiquid)
            # still have a market-cap band there.
            market_caps = {symbol: category for symbol, category in db.execute(
                "SELECT symbol,category FROM market_cap_categories "
                "WHERE category IS NOT NULL"
            )}
            company_names = {symbol: company for symbol, company in db.execute(
                "SELECT symbol,company FROM value_stock_universe WHERE company IS NOT NULL"
            )}
            subsectors = {}
            try:
                subsectors = {symbol: subsector for symbol, subsector in db.execute(
                    "SELECT symbol,subsector FROM stock_classifications WHERE subsector IS NOT NULL"
                )}
            except sqlite3.Error:
                subsectors = {}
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
            new_rows = []
            for rank, symbol, sector, score, coverage, status, metrics_json in rows:
                metrics = json.loads(metrics_json or "{}")
                new_rows.append({
                    "rank": rank,
                    "symbol": symbol,
                    "company_name": company_names.get(symbol, ""),
                    "sector": sector,
                    "subsector": subsectors.get(symbol, "") or "",
                    "value_score": score,
                    "data_coverage": coverage,
                    "score_status": status,
                    "market_cap": market_caps.get(symbol, "Unclassified"),
                    "pe": metrics.get("PE") if "PE" in metrics else None,
                    "ev_ebitda": metrics.get("EV_EBITDA") if "EV_EBITDA" in metrics else None,
                })
            target = PUBLIC_DIR / f"{snapshot_date}.json"
            published_rows = new_rows
            existing_payload: dict[str, object] = {}
            if symbol_filter is not None:
                if target.is_file():
                    try:
                        loaded = json.loads(target.read_text(encoding="utf-8"))
                        existing_payload = loaded if isinstance(loaded, dict) else {}
                    except (OSError, json.JSONDecodeError):
                        existing_payload = {}
                # Replace only the requested symbols; keep the rest of the file.
                kept = [row for row in existing_payload.get("rows", [])  # type: ignore[union-attr]
                        if str(row.get("symbol", "")).upper() not in symbol_filter]
                published_rows = kept + [row for row in new_rows
                                         if row["symbol"].upper() in symbol_filter]
                published_rows.sort(key=lambda row: (
                    row.get("rank") is None, row.get("rank") or 0, row.get("symbol") or "",
                ))
            payload = {
                "snapshot_date": snapshot_date,
                "publication_status": publication_status,
                "sector_momentum": existing_payload.get("sector_momentum", sector_momentum),
                "rows": published_rows,
            }
            target.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
            total_rows += len(published_rows)

    if not snapshot_dates and symbol_filter is None:
        keep_files = {f"{snapshot_date}.json" for snapshot_date in snapshots}
        for stale_file in PUBLIC_DIR.glob("*.json"):
            if stale_file.name != "index.json" and stale_file.name not in keep_files:
                stale_file.unlink()

    index = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "publication_status": publication_status,
        "snapshot_dates": selected_snapshots,
    }
    (PUBLIC_DIR / "index.json").write_text(
        json.dumps(index, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    print(f"Published {total_rows} Value rank row(s) across {len(selected_snapshots)} snapshot(s).")
    return total_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", action="append", dest="snapshot_dates",
                        help="Publish only this snapshot date; repeatable")
    parser.add_argument("--symbol", action="append", dest="symbols",
                        help="Republish only this symbol, keeping the rest of the snapshot; repeatable")
    args = parser.parse_args()
    export_value_ranks(snapshot_dates=args.snapshot_dates, symbols=args.symbols)


if __name__ == "__main__":
    main()
