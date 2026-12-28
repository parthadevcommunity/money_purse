"""Fetch and store financial data from Screener.in for a stock.

Usage:
    python3 -m market_analytics.tools.screener_financials fetch --symbol TCS
    python3 -m market_analytics.tools.screener_financials fetch --symbols TCS,RELIANCE,INFY
    python3 -m market_analytics.tools.screener_financials show --symbol TCS
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

DEFAULT_DATABASE = "nse_stock_prices.sqlite3"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / DEFAULT_DATABASE
BASE_URL = "https://www.screener.in/company/{symbol}/{suffix}/"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; money_purse/1.0)"}


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _to_number(text: str | None) -> float | None:
    if text is None:
        return None
    text = text.strip().replace(",", "")
    if text in ("", "-", "NA", "N/A", "null"):
        return None
    text = text.replace("%", "")
    try:
        return float(text)
    except ValueError:
        match = re.search(r"-?\d+(\.\d+)?", text)
        if match:
            try:
                return float(match.group(0))
            except ValueError:
                return None
        return None


def _statement_key(heading: str | None) -> str | None:
    if not heading:
        return None
    low = heading.lower()
    if "peer" in low or "insight" in low:
        return None
    if "quarter" in low:
        return "quarterly"
    if "profit" in low:
        return "profit_loss"
    if "balance" in low:
        return "balance_sheet"
    if "cash" in low:
        return "cash_flow"
    if "ratio" in low:
        return "ratios"
    if "shareholding" in low:
        return "shareholding"
    return None


def fetch_page(symbol: str) -> str:
    symbol = symbol.strip().upper()
    for suffix in ("consolidated", ""):
        url = BASE_URL.format(symbol=symbol, suffix=suffix)
        try:
            response = requests.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException:
            continue
        if response.status_code == 200 and ("Profit &amp; Loss" in response.text or "Balance Sheet" in response.text):
            return response.text
    raise RuntimeError(f"Could not fetch Screener page for {symbol}")


def parse_tables(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    tables = soup.find_all("table")
    results: list[dict[str, Any]] = []
    for table in tables:
        prev = table.find_previous(["h2", "h3", "h4"])
        heading = prev.get_text(" ", strip=True) if prev else ""
        statement = _statement_key(heading)
        if statement is None:
            continue
        rows = table.find_all("tr")
        if not rows:
            continue
        header_cells = [c.get_text(" ", strip=True) for c in rows[0].find_all(["th", "td"])]
        if len(header_cells) < 2 or header_cells[0].strip() not in ("", "Particulars", "Ratios"):
            continue
        periods = [h.strip() for h in header_cells[1:]]
        if not any(periods):
            continue
        unit = "%" if statement == "shareholding" else None
        for row in rows[1:]:
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["th", "td"])]
            if not cells:
                continue
            metric = cells[0].strip()
            if not metric:
                continue
            values = cells[1:]
            # pad
            while len(values) < len(periods):
                values.append("")
            for index, period in enumerate(periods):
                if not period:
                    continue
                value = _to_number(values[index] if index < len(values) else None)
                results.append({
                    "statement": statement,
                    "period": period,
                    "metric": metric,
                    "value": value,
                    "unit": unit,
                })
    return results


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS screener_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            source_url TEXT NOT NULL,
            raw_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS screener_metrics (
            symbol TEXT NOT NULL,
            statement TEXT NOT NULL,
            period TEXT NOT NULL,
            metric TEXT NOT NULL,
            value REAL,
            unit TEXT,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (symbol, statement, period, metric)
        );
        CREATE INDEX IF NOT EXISTS idx_screener_metrics_symbol_statement
            ON screener_metrics (symbol, statement, period);
        """
    )
    db.commit()


def fetch_symbol(symbol: str, db_path: Path) -> dict[str, Any]:
    symbol = symbol.strip().upper()
    html = fetch_page(symbol)
    metrics = parse_tables(html)
    fetched_at = _now_utc()
    source_url = f"https://www.screener.in/company/{symbol}/consolidated/"
    db = sqlite3.connect(str(db_path), timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    db.execute(
        "INSERT INTO screener_snapshots (symbol, fetched_at, source_url, raw_json) VALUES (?,?,?,?)",
        (symbol, fetched_at, source_url, json.dumps({"metrics_count": len(metrics)})),
    )
    for item in metrics:
        db.execute(
            """INSERT OR REPLACE INTO screener_metrics
               (symbol, statement, period, metric, value, unit, fetched_at)
               VALUES (?,?,?,?,?,?,?)""",
            (symbol, item["statement"], item["period"], item["metric"],
             item["value"], item["unit"], fetched_at),
        )
    db.commit()
    counts: dict[str, int] = {}
    for item in metrics:
        counts[item["statement"]] = counts.get(item["statement"], 0) + 1
    db.close()
    return {"symbol": symbol, "metrics": len(metrics), "by_statement": counts, "fetched_at": fetched_at}


def cmd_fetch(args: argparse.Namespace) -> int:
    symbols: list[str] = []
    if args.symbol:
        symbols.append(args.symbol)
    if args.symbols:
        symbols.extend(part.strip() for part in args.symbols.split(",") if part.strip())
    if not symbols:
        print("Provide --symbol or --symbols")
        return 1
    db_path = Path(args.database)
    for symbol in symbols:
        try:
            result = fetch_symbol(symbol, db_path)
            print(json.dumps(result))
        except Exception as error:  # noqa: BLE001
            print(f"{symbol}: ERROR {error}")
        time.sleep(1)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    symbol = args.symbol.strip().upper()
    snapshots = db.execute(
        "SELECT id, fetched_at, source_url, raw_json FROM screener_snapshots WHERE symbol=? ORDER BY id DESC LIMIT ?",
        (symbol, args.limit),
    ).fetchall()
    if not snapshots:
        print("No snapshot. Run fetch first.")
        return 1
    for snap in snapshots:
        print(f"snapshot {snap['id']}: fetched_at={snap['fetched_at']} url={snap['source_url']} {snap['raw_json']}")
    statement = args.statement
    period = args.period
    where = ["symbol=?"]
    params: list[Any] = [symbol]
    if statement:
        where.append("statement=?")
        params.append(statement)
    if period:
        where.append("period=?")
        params.append(period)
    params.append(args.limit)
    rows = db.execute(
        f"SELECT statement, period, metric, value, unit FROM screener_metrics WHERE {' AND '.join(where)} ORDER BY statement, period, metric LIMIT ?",
        params,
    ).fetchall()
    print(f"metrics shown: {len(rows)}")
    for row in rows:
        unit = f" {row['unit']}" if row["unit"] else ""
        print(f"{row['statement']} | {row['period']} | {row['metric']} = {row['value']}{unit}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=str(DEFAULT_DB_PATH))
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="fetch Screener data for one or more symbols")
    fetch.add_argument("--symbol")
    fetch.add_argument("--symbols")
    fetch.set_defaults(func=cmd_fetch)

    show = sub.add_parser("show", help="print saved screener snapshot and metrics for a symbol")
    show.add_argument("--symbol", required=True)
    show.add_argument("--statement")
    show.add_argument("--period")
    show.add_argument("--limit", type=int, default=40)
    show.set_defaults(func=cmd_show)

    args = parser.parse_args()
    if not hasattr(args, "func"):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())