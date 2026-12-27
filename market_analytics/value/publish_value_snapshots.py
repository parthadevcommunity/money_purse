"""Fill ``value_metric_snapshots`` from the verified Value rows.

Phase 8 of the Value pipeline. Each row copies one verified row from
``value_factor_scores`` into the production snapshot table, so an agent can
read the nine metric values as columns with one source row per symbol and day.

A row is written only when every source fact is present:

* the preview row has ``nse_period_end``, ``nse_filing_date`` and
  ``price_date``
* the NSE rendered filing for the symbol has a ``source_url`` and the same
  period end and filing date as the preview row (a mismatch is skipped, not
  guessed)
* ``daily_prices`` has a close on ``price_date``

Values that are not stored per snapshot stay ``NULL`` and the reason is kept
in ``metrics_json`` under ``missing``:

* ``shares``, ``market_cap``, ``enterprise_value``: the inventory holds only
  the current values, not the values used on each snapshot date.

``metrics_json`` keeps the nine metric values, the metric source label and
ticker from ``value_metric_input_inventory.sources_json``, the price date and
the missing reasons. The per metric fetch time is left out, because the
inventory only keeps the latest fetch time.

Run without ``--apply`` to see the decision only.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"

# Column name in value_metric_snapshots -> key in preview metrics_json.
METRIC_COLUMNS = {
    "pe": "PE", "pb": "PB", "ev_ebitda": "EV_EBITDA",
    "fcf_yield": "FCF_YIELD", "ocf_ev_yield": "OCF_EV_YIELD",
    "roe": "ROE", "roce": "ROCE", "debt_equity": "DEBT_EQUITY",
    "earnings_growth": "EARNINGS_GROWTH",
}

# Key in inventory sources_json["ranking_metrics"] for each metric.
METRIC_SOURCE_KEYS = {
    "PE": "pe", "PB": "pb", "EV_EBITDA": "ev_ebitda",
    "FCF_YIELD": "fcf_yield_ttm_pct", "OCF_EV_YIELD": "ocf_ev_yield_ttm_pct",
    "ROE": "roe", "ROCE": "roce", "DEBT_EQUITY": "debt_equity",
    "EARNINGS_GROWTH": "earnings_growth",
}

NOT_STORED_PER_SNAPSHOT = {
    "shares": "inventory keeps only the current share count, not the count on the snapshot date",
    "market_cap": "inventory keeps only the current market cap, not the value on the snapshot date",
    "enterprise_value": "inventory keeps only the current enterprise value, not the value on the snapshot date",
}


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _metric_sources(sources_json: str | None) -> dict[str, str]:
    try:
        sources = json.loads(sources_json or "{}")
    except json.JSONDecodeError:
        return {}
    ranking = sources.get("ranking_metrics") or {}
    labels: dict[str, str] = {}
    for metric, key in METRIC_SOURCE_KEYS.items():
        entry = ranking.get(key) or {}
        source = str(entry.get("source") or "").strip()
        ticker = str(entry.get("ticker") or "").strip()
        if source:
            labels[metric] = f"{source} ({ticker})" if ticker else source
    return labels


def build_rows(db: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, int]]:
    db.row_factory = sqlite3.Row
    rows = db.execute("""
        SELECT f.snapshot_date, f.symbol, f.sector, f.metrics_json AS score_metrics_json,
               p.nse_period_end, p.nse_filing_date, p.price_date,
               p.metrics_json AS preview_metrics_json,
               r.period_end AS filing_period_end, r.filing_date AS filing_date_imported,
               r.source_url, d.close AS close_price, u.isin,
               i.sources_json
        FROM value_factor_scores f
        JOIN value_provisional_rank_preview p
          ON p.snapshot_date=f.snapshot_date AND p.symbol=f.symbol
        JOIN value_metric_input_inventory i ON i.symbol=f.symbol
        LEFT JOIN value_rendered_filing_imports r ON r.filing_key=i.nse_filing_key
        LEFT JOIN daily_prices d
          ON d.symbol=f.symbol AND d.trade_date=p.price_date
        LEFT JOIN value_stock_universe u ON u.symbol=f.symbol
        WHERE f.score_status='VERIFIED'
        ORDER BY f.snapshot_date, f.symbol
    """).fetchall()

    counts = {"verified_rows": len(rows), "missing_filing_fields": 0,
              "filing_mismatch": 0, "missing_price": 0, "fillable": 0}
    output: list[dict[str, Any]] = []
    cached_sources: dict[str, dict[str, str]] = {}
    for row in rows:
        if (not row["nse_period_end"] or not row["nse_filing_date"]
                or not row["price_date"] or not row["source_url"]):
            counts["missing_filing_fields"] += 1
            continue
        if (row["filing_period_end"] != row["nse_period_end"]
                or row["filing_date_imported"] != row["nse_filing_date"]):
            counts["filing_mismatch"] += 1
            continue
        price = _number(row["close_price"])
        if price is None:
            counts["missing_price"] += 1
            continue

        try:
            metrics = json.loads(row["preview_metrics_json"] or "{}")
        except json.JSONDecodeError:
            metrics = {}
        symbol = row["symbol"]
        if symbol not in cached_sources:
            cached_sources[symbol] = _metric_sources(row["sources_json"])
        missing: dict[str, str] = dict(NOT_STORED_PER_SNAPSHOT)
        if not row["isin"]:
            missing["isin"] = "symbol not in value_stock_universe"
        for column, key in METRIC_COLUMNS.items():
            if _number(metrics.get(key)) is None:
                missing[column] = f"metric {key} is NULL"

        payload = {
            "metrics": {key: _number(metrics.get(key)) for key in METRIC_COLUMNS.values()},
            "metric_sources": cached_sources[symbol],
            "price_source": "daily_prices.close on price_date; INR per share",
            "price_date": row["price_date"],
            "missing": missing,
        }
        record: dict[str, Any] = {
            "snapshot_date": row["snapshot_date"], "symbol": symbol,
            "sector": row["sector"], "isin": row["isin"],
            "period_end": row["nse_period_end"], "filing_date": row["nse_filing_date"],
            "source_url": row["source_url"], "price": price,
            "shares": None, "market_cap": None, "enterprise_value": None,
            "metrics_json": json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                       allow_nan=False),
        }
        for column, key in METRIC_COLUMNS.items():
            record[column] = _number(metrics.get(key))
        output.append(record)
        counts["fillable"] += 1
    return output, counts


def publish(db: sqlite3.Connection, *, apply: bool,
            snapshots: list[str] | None = None) -> dict[str, Any]:
    rows, counts = build_rows(db)
    if snapshots:
        wanted = set(snapshots)
        rows = [row for row in rows if row["snapshot_date"] in wanted]
    by_date: dict[str, int] = {}
    for row in rows:
        by_date[row["snapshot_date"]] = by_date.get(row["snapshot_date"], 0) + 1
    report: dict[str, Any] = {"apply": apply, **counts,
                              "rows_to_write": len(rows), "rows_by_date": by_date}
    if not apply:
        report["rows_written"] = 0
        return report
    columns = ["snapshot_date", "symbol", "sector", "isin", "period_end", "filing_date",
               "source_url", "price", "shares", "market_cap", "enterprise_value",
               *METRIC_COLUMNS.keys(), "metrics_json"]
    updates = ", ".join(f"{column}=excluded.{column}" for column in columns[2:])
    sql = (f"INSERT INTO value_metric_snapshots({','.join(columns)}) "
           f"VALUES({','.join('?' for _ in columns)}) "
           f"ON CONFLICT(snapshot_date, symbol) DO UPDATE SET {updates}")
    db.executemany(sql, [tuple(row[column] for column in columns) for row in rows])
    db.commit()
    report["rows_written"] = len(rows)
    report["table_rows"] = db.execute(
        "SELECT COUNT(*) FROM value_metric_snapshots").fetchone()[0]
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--snapshot", action="append", dest="snapshots",
                        help="Limit to this snapshot date; repeatable")
    parser.add_argument("--apply", action="store_true",
                        help="Write value_metric_snapshots; without it the run is a dry run")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=60) as db:
        report = publish(db, apply=args.apply, snapshots=args.snapshots)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
