"""Create a review-only Value ranking from the normalized input inventory.

This preview is for ranking discovery before Nifty 500 validation. It writes
only to ``value_provisional_rank_preview`` and never accepts financial facts,
updates production snapshots, or publishes ranks.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from value_fundamentals import LOWER_BETTER, MIN_SECTOR_PEERS, WEIGHTS, percentile

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "nse_stock_prices.sqlite3"
MINIMUM_COVERAGE = 80.0

INPUT_FIELDS = {
    "PE": "pe", "PB": "pb", "EV_EBITDA": "ev_ebitda",
    "FCF_YIELD": "fcf_yield_ttm_pct", "OCF_EV_YIELD": "ocf_ev_yield_ttm_pct",
    "ROE": "roe", "ROCE": "roce", "DEBT_EQUITY": "debt_equity",
    "EARNINGS_GROWTH": "earnings_growth",
}


def _number(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS value_provisional_rank_preview (
        snapshot_date TEXT NOT NULL,
        symbol TEXT NOT NULL,
        sector TEXT,
        value_score REAL,
        value_rank INTEGER,
        data_coverage REAL NOT NULL,
        score_status TEXT NOT NULL,
        metrics_json TEXT NOT NULL,
        missing_metrics_json TEXT NOT NULL,
        nse_period_end TEXT,
        nse_filing_date TEXT,
        nse_basis TEXT,
        upstox_snapshot_date TEXT,
        price_date TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(snapshot_date,symbol)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS value_provisional_peer_stats (
        snapshot_date TEXT NOT NULL,
        sector TEXT NOT NULL,
        metric TEXT NOT NULL,
        peer_count INTEGER NOT NULL,
        peer_status TEXT NOT NULL,
        PRIMARY KEY(snapshot_date,sector,metric)
    )""")


def build_preview(db: sqlite3.Connection, as_of: str | None = None) -> dict[str, int | str]:
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    if as_of is None:
        row = db.execute("SELECT MAX(trade_date) FROM daily_prices WHERE close IS NOT NULL").fetchone()
        as_of = row[0] or date.today().isoformat()
    date.fromisoformat(as_of)

    sectors = {row[0]: row[1] for row in db.execute(
        "SELECT symbol,sector FROM stock_classifications WHERE sector IS NOT NULL AND sector<>''")}
    sectors.update({row[0]: row[1] for row in db.execute(
        "SELECT symbol,sector FROM value_stock_universe WHERE sector IS NOT NULL AND sector<>''")
        if row[0] not in sectors})
    inventory = db.execute("""SELECT symbol,inputs_json,nse_period_end,nse_filing_date,
        nse_consolidation,nse_status,upstox_snapshot_date,momentum_price_date,normalized_financials_json
        FROM value_metric_input_inventory""").fetchall()

    rows: list[dict[str, Any]] = []
    for record in inventory:
        symbol = record["symbol"]
        sector = sectors.get(symbol)
        if not sector or "financial" in sector.casefold() or "bank" in sector.casefold():
            continue
        inputs = json.loads(record["inputs_json"] or "{}")
        metrics: dict[str, float | None] = {}
        for metric, field in INPUT_FIELDS.items():
            value = _number(inputs.get(field))
            if metric in {"PE", "PB", "EV_EBITDA"} and value is not None and value <= 0:
                value = None
            if metric == "DEBT_EQUITY" and value is not None and value < 0:
                value = None
            metrics[metric] = value
        missing = [metric for metric, value in metrics.items() if value is None]
        rows.append({"symbol": symbol, "sector": sector, "metrics": metrics,
                     "missing": missing, "nse_period_end": record["nse_period_end"],
                     "nse_filing_date": record["nse_filing_date"],
                     "nse_basis": record["nse_consolidation"],
                     "nse_status": record["nse_status"],
                     "upstox_snapshot_date": record["upstox_snapshot_date"],
                     "price_date": record["momentum_price_date"]})

    peer_values: dict[tuple[str, str], list[float]] = {}
    for row in rows:
        for metric, value in row["metrics"].items():
            if value is not None:
                peer_values.setdefault((row["sector"], metric), []).append(value)

    db.execute("DELETE FROM value_provisional_peer_stats WHERE snapshot_date=?", (as_of,))
    for (sector, metric), values in peer_values.items():
        db.execute("INSERT INTO value_provisional_peer_stats VALUES(?,?,?,?,?)",
                   (as_of, sector, metric, len(values),
                    "READY" if len(values) >= MIN_SECTOR_PEERS else "INSUFFICIENT"))

    provisional: list[dict[str, Any]] = []
    for row in rows:
        points = coverage = 0.0
        insufficient_peers: list[str] = []
        for metric, weight in WEIGHTS.items():
            value = row["metrics"].get(metric)
            peers = peer_values.get((row["sector"], metric), [])
            if value is None or len(peers) < MIN_SECTOR_PEERS:
                if value is not None and len(peers) < MIN_SECTOR_PEERS:
                    insufficient_peers.append(metric)
                continue
            points += percentile(value, peers, metric in LOWER_BETTER) * weight
            coverage += weight
        score = round(points / coverage, 2) if coverage else None
        source_missing = []
        if row["nse_status"] != "PARSED":
            source_missing.append("nse_filing_not_parsed")
        if not row["price_date"]:
            source_missing.append("price_missing")
        status = ("PROVISIONAL_REVIEW" if score is not None and coverage >= MINIMUM_COVERAGE
                  and not source_missing else "INCOMPLETE")
        provisional.append({**row, "value_score": score, "data_coverage": coverage,
                            "score_status": status,
                            "missing": sorted(set(row["missing"] + insufficient_peers + source_missing))})

    rankable = sorted((row for row in provisional if row["score_status"] == "PROVISIONAL_REVIEW"),
                      key=lambda row: (-float(row["value_score"]), row["symbol"]))
    ranks = {row["symbol"]: index for index, row in enumerate(rankable, 1)}
    db.execute("DELETE FROM value_provisional_rank_preview WHERE snapshot_date=?", (as_of,))
    for row in provisional:
        db.execute("""INSERT INTO value_provisional_rank_preview(
            snapshot_date,symbol,sector,value_score,value_rank,data_coverage,score_status,
            metrics_json,missing_metrics_json,nse_period_end,nse_filing_date,nse_basis,
            upstox_snapshot_date,price_date
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            as_of, row["symbol"], row["sector"], row["value_score"], ranks.get(row["symbol"]),
            row["data_coverage"], row["score_status"],
            json.dumps(row["metrics"], allow_nan=False), json.dumps(row["missing"]),
            row["nse_period_end"], row["nse_filing_date"], row["nse_basis"],
            row["upstox_snapshot_date"], row["price_date"],
        ))
    db.commit()
    return {"snapshot_date": as_of, "stocks_with_sector": len(rows),
            "provisional_ranked": len(rankable), "incomplete": len(provisional) - len(rankable)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--as-of", help="Snapshot date; defaults to latest Momentum price date")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=60) as db:
        result = build_preview(db, args.as_of)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
