"""Find stocks near their 52-week high from cached SQLite prices.

A 52-week high entry is a stock whose latest close is within a chosen
percentage below the highest high of the last 365 calendar days. Results
are enriched with sector, market-cap category and a volume ratio.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"


def _maps(connection: sqlite3.Connection):
    sectors: dict[str, str] = {}
    companies: dict[str, str] = {}
    caps: dict[str, str] = {}
    cap_values: dict[str, float] = {}
    try:
        for symbol, sector in connection.execute(
            "SELECT symbol, sector FROM stock_classifications"
        ).fetchall():
            if sector:
                sectors[symbol] = sector
    except sqlite3.Error:
        pass
    try:
        for symbol, company, category, avg_mc in connection.execute(
            "SELECT symbol, company, category, average_market_cap FROM market_cap_categories"
        ).fetchall():
            if company:
                companies[symbol] = company
            if category:
                caps[symbol] = category
            if avg_mc is not None:
                cap_values[symbol] = float(avg_mc)
    except sqlite3.Error:
        pass
    return sectors, companies, caps, cap_values


def find_52w_highs(
    database: Path,
    max_gap_pct: float = 20.0,
    min_market_cap: float = 0.0,
    limit: int | None = None,
) -> list[dict]:
    """Return stocks within ``max_gap_pct`` below their 52-week high."""
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        query = """
        WITH latest AS (
            SELECT symbol,
                   trade_date AS last_date,
                   close AS last_close,
                   volume AS last_volume
            FROM daily_prices
            WHERE (symbol, trade_date) IN (
                SELECT symbol, MAX(trade_date) FROM daily_prices GROUP BY symbol
            )
        ),
        high52 AS (
            SELECT d.symbol, MAX(d.high) AS high_52w
            FROM daily_prices d
            JOIN latest l ON l.symbol = d.symbol
            WHERE d.trade_date >= date(l.last_date, '-365 days')
            GROUP BY d.symbol
        ),
        vol AS (
            SELECT symbol, AVG(volume) AS avg_volume_20
            FROM (
                SELECT symbol, volume,
                       ROW_NUMBER() OVER (
                           PARTITION BY symbol ORDER BY trade_date DESC
                       ) AS rn
                FROM daily_prices
            )
            WHERE rn <= 20
            GROUP BY symbol
        )
        SELECT l.symbol, l.last_date, l.last_close, l.last_volume,
               h.high_52w, v.avg_volume_20
        FROM latest l
        JOIN high52 h ON h.symbol = l.symbol
        LEFT JOIN vol v ON v.symbol = l.symbol
        """
        rows = connection.execute(query).fetchall()
        sectors, companies, caps, cap_values = _maps(connection)
        results: list[dict] = []
        for row in rows:
            last_close = row["last_close"]
            high_52w = row["high_52w"]
            if last_close is None or high_52w is None or high_52w <= 0:
                continue
            gap_pct = (float(high_52w) - float(last_close)) / float(high_52w) * 100.0
            if gap_pct > max_gap_pct:
                continue
            if gap_pct < 0:
                gap_pct = 0.0
            symbol = row["symbol"]
            mc_value = cap_values.get(symbol)
            if min_market_cap > 0:
                if mc_value is None or mc_value < min_market_cap:
                    continue
            avg_volume = row["avg_volume_20"]
            volume_ratio = None
            if avg_volume and avg_volume > 0 and row["last_volume"] is not None:
                volume_ratio = float(row["last_volume"]) / float(avg_volume)
            results.append(
                {
                    "symbol": symbol,
                    "company": companies.get(symbol, ""),
                    "sector": sectors.get(symbol, ""),
                    "market_cap": caps.get(symbol, ""),
                    "market_cap_value": round(mc_value, 2) if mc_value is not None else None,
                    "last_date": row["last_date"],
                    "close": round(float(last_close), 2),
                    "high_52w": round(float(high_52w), 2),
                    "gap_pct": round(gap_pct, 2),
                    "volume": row["last_volume"],
                    "avg_volume_20": round(float(avg_volume), 2) if avg_volume is not None else None,
                    "volume_ratio": round(volume_ratio, 2) if volume_ratio is not None else None,
                }
            )
        results.sort(key=lambda item: (item["gap_pct"], -(item["volume_ratio"] or 0)))
        if limit is not None:
            results = results[:limit]
        return results
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--max-gap-pct", type=float, default=20.0)
    parser.add_argument("--min-market-cap", type=float, default=0.0)
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    rows = find_52w_highs(
        args.database,
        max_gap_pct=args.max_gap_pct,
        min_market_cap=args.min_market_cap,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps(rows, indent=2))
        return
    print(f"{'Symbol':12} {'Close':>10} {'52WHigh':>10} {'Gap%':>8} {'VolRatio':>9}")
    for row in rows:
        print(
            f"{row['symbol'][:12]:12} {row['close']:10.2f} {row['high_52w']:10.2f} "
            f"{row['gap_pct']:8.2f} {str(row['volume_ratio']):>9}"
        )


if __name__ == "__main__":
    main()