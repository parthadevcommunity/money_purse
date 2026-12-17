#!/usr/bin/env python3
"""Export eligible Growth ranks as compact, public GitHub Pages JSON."""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from market_analytics import PROJECT_ROOT
from market_analytics.publishing.publish_rank_history import select_snapshots
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
PUBLIC_DIR = ROOT / "docs" / "growth-ranks"
logger = logging.getLogger(__name__)
METRICS = ("revenue_growth", "ebitda_growth", "pat_growth", "eps_growth", "ocf_growth",
           "roe", "roce", "margin_improvement", "debt_equity")


def export_growth_ranks(*, snapshot_dates: list[str] | None = None,
                        symbols: list[str] | None = None) -> int:
    """Publish Growth ranks; optionally limit to dates and/or republish symbols."""
    if not DATABASE.is_file():
        raise SystemExit(f"Database not found: {DATABASE}")
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True) as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='growth_scores'").fetchone()
        if not table:
            raise SystemExit("Growth score table is missing; run growth_ranking.py first.")
        snapshots = [row[0] for row in db.execute(
            "SELECT DISTINCT snapshot_date FROM growth_scores ORDER BY snapshot_date DESC")]
        if not snapshots:
            raise SystemExit("No Growth score snapshots are available to publish.")
        symbol_filter = {item.strip().upper() for item in symbols} if symbols else None
        selected_snapshots = select_snapshots(snapshots, snapshot_dates)
        market_caps = {symbol: category for symbol, category in db.execute(
            "SELECT symbol,category FROM market_cap_categories")}
        subsectors = {}
        try:
            subsectors = {symbol: subsector for symbol, subsector in db.execute(
                "SELECT symbol,subsector FROM stock_classifications WHERE subsector IS NOT NULL")}
        except sqlite3.Error:
            subsectors = {}
        market_cap_as_of = db.execute("SELECT MAX(as_of) FROM market_cap_categories").fetchone()[0]
        summaries = {}
        total_rows = 0
        for snapshot in selected_snapshots:
            raw = db.execute("SELECT symbol,company_name,sector,financial_year,statement_basis,"
                "revenue_growth,ebitda_growth,pat_growth,eps_growth,ocf_growth,roe,roce,"
                "margin_improvement,debt_equity,final_score,data_coverage,audit_json "
                "FROM growth_scores WHERE snapshot_date=? AND eligible=1 "
                "ORDER BY final_score DESC,symbol", (snapshot,)).fetchall()
            all_rows = db.execute("SELECT " + ",".join(METRICS) + ",data_coverage,eligible "
                "FROM growth_scores WHERE snapshot_date=?", (snapshot,)).fetchall()
            missing = {metric: sum(row[index] is None for row in all_rows)
                       for index, metric in enumerate(METRICS)}
            full_coverage = sum(row[-2] == 1 for row in all_rows)
            rows = []
            for rank, values in enumerate(raw, 1):
                (symbol, company, sector, year, basis, revenue, ebitda, pat, eps, ocf,
                 roe, roce, margin, debt_equity, score, coverage, audit_json) = values
                audit = json.loads(audit_json or "{}")
                rows.append({"rank": rank, "symbol": symbol, "company_name": company or "",
                    "sector": sector or "Unclassified",
                    "subsector": subsectors.get(symbol, "") or "",
                    "market_cap": market_caps.get(symbol, "Unclassified"),
                    "source_validation_status": audit.get("source_validation_status", "NOT_RECORDED"),
                    "financial_year": year,
                    "statement_basis": basis, "revenue_growth": revenue,
                    "ebitda_growth": ebitda, "pat_growth": pat, "eps_growth": eps,
                    "ocf_growth": ocf, "roe": roe, "roce": roce,
                    "margin_improvement": margin, "debt_equity": debt_equity,
                    "final_score": score, "data_coverage": coverage})
            target = PUBLIC_DIR / f"{snapshot}.json"
            published_rows = rows
            if symbol_filter is not None:
                existing_rows: list[dict[str, object]] = []
                if target.is_file():
                    try:
                        loaded = json.loads(target.read_text(encoding="utf-8"))
                        existing_rows = loaded.get("rows", []) if isinstance(loaded, dict) else []
                    except (OSError, json.JSONDecodeError):
                        existing_rows = []
                # Replace only the requested symbols; keep the rest of the file.
                published_rows = [row for row in existing_rows
                                  if str(row.get("symbol", "")).upper() not in symbol_filter]
                published_rows += [row for row in rows if row["symbol"].upper() in symbol_filter]
                published_rows.sort(key=lambda row: (
                    row.get("rank") is None, row.get("rank") or 0, row.get("symbol") or "",
                ))
            payload = {"snapshot_date": snapshot, "publication_status": "eligible_growth_ranks",
                "companies_scored": len(all_rows), "companies_ranked": len(published_rows),
                "full_coverage_companies": full_coverage,
                "market_cap_as_of": market_cap_as_of,
                "average_data_coverage": (sum(row[-2] or 0 for row in all_rows) / len(all_rows) if all_rows else 0),
                "minimum_coverage": 0.60, "minimum_sector_peers": 5,
                "missing_by_metric": missing, "rows": published_rows}
            (PUBLIC_DIR / f"{snapshot}.json").write_text(
                json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
            summaries[snapshot] = {key: payload[key] for key in (
                "companies_scored", "companies_ranked", "full_coverage_companies",
                "average_data_coverage", "missing_by_metric")}
            total_rows += len(published_rows)
    index = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "snapshot_dates": selected_snapshots, "snapshots": summaries}
    (PUBLIC_DIR / "index.json").write_text(
        json.dumps(index, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    status = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "snapshots": len(selected_snapshots),
        "snapshot_dates": selected_snapshots,
        "total_rows": total_rows,
        "latest_missing_by_metric": summaries[selected_snapshots[0]]["missing_by_metric"]
        if selected_snapshots and selected_snapshots[0] in summaries else {},
        "status": "ok",
    }
    (PUBLIC_DIR / "status.json").write_text(
        json.dumps(status, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    logger.info("Published %d Growth rank row(s) across %d snapshot(s).", total_rows, len(selected_snapshots))
    return total_rows


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", action="append", dest="snapshot_dates",
                        help="Publish only this snapshot date; repeatable")
    parser.add_argument("--symbol", action="append", dest="symbols",
                        help="Republish only this symbol, keeping the rest of the snapshot; repeatable")
    args = parser.parse_args()
    export_growth_ranks(snapshot_dates=args.snapshot_dates, symbols=args.symbols)


if __name__ == "__main__":
    main()
