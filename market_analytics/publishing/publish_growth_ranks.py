#!/usr/bin/env python3
"""Export eligible Growth ranks as compact, public GitHub Pages JSON."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
PUBLIC_DIR = ROOT / "docs" / "growth-ranks"
METRICS = ("revenue_growth", "ebitda_growth", "pat_growth", "eps_growth", "ocf_growth",
           "roe", "roce", "margin_improvement", "debt_equity")


def export_growth_ranks() -> int:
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
        market_caps = {symbol: category for symbol, category in db.execute(
            "SELECT symbol,category FROM market_cap_categories")}
        market_cap_as_of = db.execute("SELECT MAX(as_of) FROM market_cap_categories").fetchone()[0]
        summaries = {}
        total_rows = 0
        for snapshot in snapshots:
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
                    "market_cap": market_caps.get(symbol, "Unclassified"),
                    "source_validation_status": audit.get("source_validation_status", "NOT_RECORDED"),
                    "financial_year": year,
                    "statement_basis": basis, "revenue_growth": revenue,
                    "ebitda_growth": ebitda, "pat_growth": pat, "eps_growth": eps,
                    "ocf_growth": ocf, "roe": roe, "roce": roce,
                    "margin_improvement": margin, "debt_equity": debt_equity,
                    "final_score": score, "data_coverage": coverage})
            payload = {"snapshot_date": snapshot, "publication_status": "eligible_growth_ranks",
                "companies_scored": len(all_rows), "companies_ranked": len(rows),
                "full_coverage_companies": full_coverage,
                "market_cap_as_of": market_cap_as_of,
                "average_data_coverage": (sum(row[-2] or 0 for row in all_rows) / len(all_rows) if all_rows else 0),
                "minimum_coverage": 0.60, "minimum_sector_peers": 5,
                "missing_by_metric": missing, "rows": rows}
            (PUBLIC_DIR / f"{snapshot}.json").write_text(
                json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
            summaries[snapshot] = {key: payload[key] for key in (
                "companies_scored", "companies_ranked", "full_coverage_companies",
                "average_data_coverage", "missing_by_metric")}
            total_rows += len(rows)
    index = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "snapshot_dates": snapshots, "snapshots": summaries}
    (PUBLIC_DIR / "index.json").write_text(
        json.dumps(index, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    print(f"Published {total_rows} Growth rank row(s) across {len(snapshots)} snapshot(s).")
    return total_rows


if __name__ == "__main__":
    export_growth_ranks()
