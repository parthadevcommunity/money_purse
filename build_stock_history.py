#!/usr/bin/env python3
"""Build per-stock history JSON (value or growth) from published rank snapshots."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"


def build_value():
    snaps = sorted((DOCS / "value-ranks").glob("*.json"))
    # exclude index.json
    snaps = [p for p in snaps if p.name != "index.json"]
    snapshot_dates = []
    stocks = {}
    for p in snaps:
        data = json.loads(p.read_text())
        date = data.get("snapshot_date") or p.stem
        snapshot_dates.append(date)
        for row in data.get("rows", []):
            sym = row.get("symbol")
            if not sym:
                continue
            entry = stocks.setdefault(sym, {
                "company": row.get("company_name") or sym,
                "sector": row.get("sector") or "",
                "market_cap": row.get("market_cap") or "",
                "points": [],
            })
            entry["company"] = row.get("company_name") or entry["company"]
            entry["sector"] = row.get("sector") or entry["sector"]
            entry["market_cap"] = row.get("market_cap") or entry["market_cap"]
            entry["points"].append({
                "date": date,
                "rank": row.get("rank"),
                "value_score": row.get("value_score"),
                "pe": row.get("pe"),
                "ev_ebitda": row.get("ev_ebitda"),
                "data_coverage": row.get("data_coverage"),
            })
    out = {"snapshot_dates": snapshot_dates, "stocks": stocks}
    (DOCS / "stock-value-history.json").write_text(json.dumps(out))
    print("Wrote stock-value-history.json:", len(stocks), "stocks,", len(snapshot_dates), "snapshots")


def build_growth():
    snaps = [p for p in sorted((DOCS / "growth-ranks").glob("*.json")) if p.name != "index.json"]
    snapshot_dates = []
    stocks = {}
    keys = ["rank", "final_score", "revenue_growth", "ebitda_growth", "pat_growth",
            "eps_growth", "ocf_growth", "roe", "roce", "margin_improvement",
            "debt_equity", "data_coverage"]
    for p in snaps:
        data = json.loads(p.read_text())
        date = data.get("snapshot_date") or p.stem
        snapshot_dates.append(date)
        for row in data.get("rows", []):
            sym = row.get("symbol")
            if not sym:
                continue
            entry = stocks.setdefault(sym, {
                "company": row.get("company_name") or sym,
                "sector": row.get("sector") or "",
                "market_cap": row.get("market_cap") or "",
                "points": [],
            })
            entry["company"] = row.get("company_name") or entry["company"]
            entry["sector"] = row.get("sector") or entry["sector"]
            entry["market_cap"] = row.get("market_cap") or entry["market_cap"]
            pt = {"date": date}
            for k in keys:
                pt[k] = row.get(k)
            # normalize rank key already in keys
            entry["points"].append(pt)
    out = {"snapshot_dates": snapshot_dates, "stocks": stocks}
    (DOCS / "stock-growth-history.json").write_text(json.dumps(out))
    print("Wrote stock-growth-history.json:", len(stocks), "stocks,", len(snapshot_dates), "snapshots")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=["value", "growth", "all"], default="all")
    args = ap.parse_args()
    if args.dataset in ("value", "all"):
        build_value()
    if args.dataset in ("growth", "all"):
        build_growth()


if __name__ == "__main__":
    main()