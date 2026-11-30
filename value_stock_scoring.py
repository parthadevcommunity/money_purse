#!/usr/bin/env python3
"""Score a supplied fundamentals snapshot without touching momentum rankings.

Input is the separate ``fundamentals_snapshot`` SQLite table.
Scores are percentile-based within each sector. The module does not fetch or
invent fundamental data; callers must supply an authorized, dated snapshot.
"""

from __future__ import annotations

import argparse
import math
import sqlite3
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"

# Draft weights from the proposed Value matrix; adjust only after review.
WEIGHTS = {
    "PE": 15,
    "PB": 10,
    "EV_EBITDA": 15,
    "FCF_YIELD": 15,
    "OCF_EV_YIELD": 10,
    "ROE": 10,
    "ROCE": 10,
    "DEBT_EQUITY": 10,
    "EARNINGS_GROWTH": 5,
}
LOWER_IS_BETTER = {"PE", "PB", "EV_EBITDA", "DEBT_EQUITY"}
REQUIRED = {"SYMBOL", "SECTOR", *WEIGHTS}
DDL = """
CREATE TABLE IF NOT EXISTS fundamentals_snapshot (
    symbol TEXT NOT NULL,
    sector TEXT NOT NULL,
    report_period TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    source TEXT NOT NULL,
    pe REAL, pb REAL, ev_ebitda REAL, fcf_yield REAL,
    ocf_ev_yield REAL, roe REAL, roce REAL, debt_equity REAL,
    earnings_growth REAL,
    PRIMARY KEY (symbol, as_of_date)
)
"""


def number(value: object) -> float | None:
    if value is None or str(value).strip() in {"", "-", "NA", "N/A", "NULL"}:
        return None
    try:
        result = float(str(value).strip().replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def normalize(row: dict[str, object]) -> dict[str, object]:
    normalized = {str(key).strip().upper(): value for key, value in row.items()}
    missing = REQUIRED - normalized.keys()
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")
    symbol = str(normalized["SYMBOL"] or "").strip().upper()
    sector = str(normalized["SECTOR"] or "").strip()
    if not symbol:
        raise ValueError("Every fundamentals row must have a SYMBOL")
    result: dict[str, object] = {"SYMBOL": symbol, "SECTOR": sector}
    for metric in WEIGHTS:
        value = number(normalized.get(metric))
        # Ratios with non-positive denominators are not meaningful for a
        # conventional value comparison; yields and growth may be negative.
        invalid_if_nonpositive = {"PE", "PB", "EV_EBITDA"}
        invalid_if_negative = {"DEBT_EQUITY"}
        if value is not None and (
            (metric in invalid_if_nonpositive and value <= 0)
            or (metric in invalid_if_negative and value < 0)
        ):
            value = None
        result[metric] = value
    for field in ("REPORT_PERIOD", "AS_OF_DATE", "SOURCE"):
        result[field] = str(normalized.get(field, "") or "").strip()
    return result


def read_database(path: Path) -> list[dict[str, object]]:
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        db.execute(DDL)
        db.commit()
        rows = db.execute(
            "SELECT symbol,sector,report_period,as_of_date,source,pe,pb,ev_ebitda,"
            "fcf_yield,ocf_ev_yield,roe,roce,debt_equity,earnings_growth "
            "FROM fundamentals_snapshot "
            "WHERE as_of_date=(SELECT MAX(as_of_date) FROM fundamentals_snapshot)"
        ).fetchall()
    return [normalize(dict(row)) for row in rows]


def metric_score(value: float, peers: list[float], metric: str) -> float:
    """Empirical percentile, with mid-rank ties and reverse for lower-is-better."""
    less = sum(peer < value for peer in peers)
    equal = sum(peer == value for peer in peers)
    percentile = 100 * (less + (equal - 1) / 2) / (len(peers) - 1) if len(peers) > 1 else 50.0
    return 100 - percentile if metric in LOWER_IS_BETTER else percentile


def score_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    seen: set[str] = set()
    for row in rows:
        if row["SYMBOL"] in seen:
            raise ValueError(f"Duplicate symbol in snapshot: {row['SYMBOL']}")
        seen.add(str(row["SYMBOL"]))

    values_by_sector_metric: dict[tuple[str, str], list[float]] = {}
    for row in rows:
        sector = str(row["SECTOR"])
        if not sector:
            continue
        for metric in WEIGHTS:
            value = row[metric]
            if value is not None:
                values_by_sector_metric.setdefault((sector, metric), []).append(float(value))

    output = []
    for row in rows:
        sector = str(row["SECTOR"])
        weighted_points = 0.0
        available_weight = 0
        for metric, weight in WEIGHTS.items():
            value = row[metric]
            peers = values_by_sector_metric.get((sector, metric), []) if sector else []
            if value is None or not peers:
                continue
            weighted_points += metric_score(float(value), peers, metric) * weight
            available_weight += weight
        coverage = available_weight
        score = round(weighted_points / available_weight, 2) if available_weight else None
        output.append({
            **row,
            "VALUE_SCORE": score,
            "VALUE_RANK": None,
            "DATA_COVERAGE": coverage,
            "SCORE_STATUS": "Complete" if coverage == 100 else "Incomplete",
        })

    # Only complete observations receive a rank; partial scores remain visible
    # but cannot outrank full-coverage records.
    rankable = sorted(
        (row for row in output if row["DATA_COVERAGE"] == 100),
        key=lambda row: (-float(row["VALUE_SCORE"]), str(row["SYMBOL"])),
    )
    for rank, row in enumerate(rankable, 1):
        row["VALUE_RANK"] = rank
    return sorted(output, key=lambda row: (row["VALUE_RANK"] is None, row["VALUE_RANK"] or 0, row["SYMBOL"]))


def save_scores(path: Path, rows: list[dict[str, object]]) -> None:
    with sqlite3.connect(path) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS fundamentals_value_scores (
                snapshot_date TEXT NOT NULL,symbol TEXT NOT NULL,sector TEXT NOT NULL,
                value_score REAL,value_rank INTEGER,data_coverage REAL NOT NULL,
                score_status TEXT NOT NULL,metrics_json TEXT NOT NULL,
                PRIMARY KEY(snapshot_date,symbol)
            )
        """)
        for row in rows:
            metrics = {metric: row.get(metric) for metric in WEIGHTS}
            db.execute("""
                INSERT INTO fundamentals_value_scores
                    (snapshot_date,symbol,sector,value_score,value_rank,data_coverage,score_status,metrics_json)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
                    sector=excluded.sector,value_score=excluded.value_score,value_rank=excluded.value_rank,
                    data_coverage=excluded.data_coverage,score_status=excluded.score_status,
                    metrics_json=excluded.metrics_json
            """, (str(row.get("AS_OF_DATE") or ""), str(row["SYMBOL"]), str(row["SECTOR"]),
                  row["VALUE_SCORE"], row["VALUE_RANK"], row["DATA_COVERAGE"], row["SCORE_STATUS"],
                  json.dumps(metrics, allow_nan=False)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="SQLite database containing fundamentals_snapshot")
    args = parser.parse_args()
    db_path = args.db or DEFAULT_DATABASE
    if not db_path.exists():
        raise SystemExit(f"Database not found: {db_path}.")
    rows = read_database(db_path)
    if not rows:
        raise SystemExit("No fundamentals rows found in SQLite; no ranking was written.")
    result = score_rows(rows)
    save_scores(db_path, result)
    print(f"Saved {len(result)} Value score rows to SQLite ({db_path})")
    print(f"Complete scores ranked: {sum(row['VALUE_RANK'] is not None for row in result)}")


if __name__ == "__main__":
    main()
