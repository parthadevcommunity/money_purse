"""Find stocks breaking out to multi-year highs from cached SQLite prices.

A breakout is a stock whose latest close is at or above the highest close
seen in the previous ``lookback_years`` years. Results are enriched with
sector, market-cap category and a volume ratio so they can be listed and
filtered on a page.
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


def _maps(connection: sqlite3.Connection) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, float]]:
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


def find_breakouts(
    database: Path,
    lookback_years: int = 3,
    min_volume_ratio: float = 0.0,
    min_market_cap: float = 0.0,
    require_prior_consolidation: bool = True,
    volume_spike_ratio: float = 2.0,
    require_volume_spike: bool = True,
    require_confirmation: bool = False,
    limit: int | None = None,
) -> list[dict]:
    """Return stocks whose latest close breaks the prior multi-year high.

    Applies the Chartink-style checks: a body (close) above the prior high,
    a healthy volume spike, prior consolidation (previous close below the
    prior high), an optional numeric market-cap floor, and an optional
    follow-through (confirmation) flag.
    """
    if lookback_years < 1:
        raise ValueError("lookback_years must be at least 1")
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        bound = f"date(l.last_date, '-{int(lookback_years)} years')"
        query = f"""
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
        prevbar AS (
            SELECT d.symbol, d.close AS prev_close
            FROM daily_prices d
            JOIN latest l ON l.symbol = d.symbol
            WHERE d.trade_date = (
                SELECT MAX(trade_date) FROM daily_prices
                WHERE symbol = d.symbol AND trade_date < l.last_date
            )
        ),
        prior AS (
            SELECT d.symbol, MAX(d.close) AS prior_max_close
            FROM daily_prices d
            JOIN latest l ON l.symbol = d.symbol
            WHERE d.trade_date < l.last_date
              AND d.trade_date >= {bound}
            GROUP BY d.symbol
        ),
        prior_date AS (
            SELECT d.symbol, MAX(d.trade_date) AS prior_high_date
            FROM daily_prices d
            JOIN latest l ON l.symbol = d.symbol
            JOIN prior p ON p.symbol = d.symbol
            WHERE d.trade_date < l.last_date
              AND d.trade_date >= {bound}
              AND d.close = p.prior_max_close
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
               p.prior_max_close, pd.prior_high_date, v.avg_volume_20,
               pb.prev_close
        FROM latest l
        JOIN prior p ON p.symbol = l.symbol
        LEFT JOIN prior_date pd ON pd.symbol = l.symbol
        LEFT JOIN vol v ON v.symbol = l.symbol
        LEFT JOIN prevbar pb ON pb.symbol = l.symbol
        """
        rows = connection.execute(query).fetchall()
        sectors, companies, caps, cap_values = _maps(connection)
        results: list[dict] = []
        for row in rows:
            last_close = row["last_close"]
            prior_max = row["prior_max_close"]
            if last_close is None or prior_max is None:
                continue
            # Full body close above resistance (close, not wick).
            if last_close < prior_max:
                continue
            prev_close = row["prev_close"]
            # Prior consolidation: previous close below the prior high.
            if require_prior_consolidation and prev_close is not None:
                if not (prev_close < prior_max):
                    continue
            # Follow-through (confirmation) flag: held above on a prior bar.
            confirmed = bool(prev_close is not None and prev_close >= prior_max)
            if require_confirmation and not confirmed:
                continue
            avg_volume = row["avg_volume_20"]
            volume_ratio = None
            if avg_volume and avg_volume > 0 and row["last_volume"] is not None:
                volume_ratio = float(row["last_volume"]) / float(avg_volume)
            # User-facing volume filter.
            if volume_ratio is not None and volume_ratio < min_volume_ratio:
                continue
            # Healthy volume spike (Chartink: > 2x 20-period average).
            if require_volume_spike:
                if volume_ratio is None or volume_ratio < volume_spike_ratio:
                    continue
            # Numeric market-cap floor (Chartink: > 1000 crore).
            symbol = row["symbol"]
            mc_value = cap_values.get(symbol)
            if min_market_cap > 0:
                if mc_value is None or mc_value < min_market_cap:
                    continue
            prior_high_date = row["prior_high_date"]
            years_since = None
            if prior_high_date:
                try:
                    delta = datetime.fromisoformat(str(row["last_date"]).split("T")[0]) - datetime.fromisoformat(str(prior_high_date).split("T")[0])
                    years_since = round(delta.days / 365.25, 2)
                except ValueError:
                    years_since = None
            breakout_pct = (float(last_close) - float(prior_max)) / float(prior_max) * 100.0
            results.append(
                {
                    "symbol": symbol,
                    "company": companies.get(symbol, ""),
                    "sector": sectors.get(symbol, ""),
                    "market_cap": caps.get(symbol, ""),
                    "market_cap_value": round(mc_value, 2) if mc_value is not None else None,
                    "last_date": row["last_date"],
                    "close": round(float(last_close), 2),
                    "prior_high": round(float(prior_max), 2),
                    "prior_high_date": prior_high_date,
                    "years_since_high": years_since,
                    "breakout_pct": round(breakout_pct, 2),
                    "volume": row["last_volume"],
                    "avg_volume_20": round(float(avg_volume), 2) if avg_volume is not None else None,
                    "volume_ratio": round(volume_ratio, 2) if volume_ratio is not None else None,
                    "confirmed": confirmed,
                    "lookback_years": lookback_years,
                }
            )
        results.sort(
            key=lambda item: (
                item["breakout_pct"],
                item["volume_ratio"] if item["volume_ratio"] is not None else 0.0,
            ),
            reverse=True,
        )
        if limit is not None:
            results = results[:limit]
        return results
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--lookback-years", type=int, default=3)
    parser.add_argument("--min-volume-ratio", type=float, default=0.0)
    parser.add_argument("--min-market-cap", type=float, default=0.0,
                        help="Minimum average market cap in crore (Chartink: 1000).")
    parser.add_argument("--no-prior-consolidation", action="store_true",
                        help="Disable the prior-consolidation check.")
    parser.add_argument("--volume-spike-ratio", type=float, default=2.0,
                        help="Required volume spike vs 20-period average (Chartink: 2.0).")
    parser.add_argument("--no-volume-spike", action="store_true",
                        help="Disable the volume-spike requirement.")
    parser.add_argument("--require-confirmation", action="store_true",
                        help="Require a follow-through (confirmation) candle.")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    rows = find_breakouts(
        args.database,
        lookback_years=args.lookback_years,
        min_volume_ratio=args.min_volume_ratio,
        min_market_cap=args.min_market_cap,
        require_prior_consolidation=not args.no_prior_consolidation,
        volume_spike_ratio=args.volume_spike_ratio,
        require_volume_spike=not args.no_volume_spike,
        require_confirmation=args.require_confirmation,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps(rows, indent=2))
        return
    print(f"{'Symbol':12} {'Close':>10} {'PriorHigh':>10} {'Breakout%':>10} {'Years':>7} {'VolRatio':>9}")
    for row in rows:
        print(
            f"{row['symbol'][:12]:12} {row['close']:10.2f} {row['prior_high']:10.2f} "
            f"{row['breakout_pct']:10.2f} {str(row['years_since_high']):>7} "
            f"{str(row['volume_ratio']):>9}"
        )


if __name__ == "__main__":
    main()
