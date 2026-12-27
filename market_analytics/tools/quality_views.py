"""Read-only quality views and a lightness check table.

Views
-----
``v_latest_price``
    The newest close for each symbol.
``v_latest_rank``
    The newest momentum snapshot for each model.
``v_symbol_news``
    One row per news post per linked symbol, from all three news tables.
``v_data_quality``
    The newest run of ``data_quality``.

``data_quality`` holds one row per table per run: row count, newest
date, days behind the newest price day, and a status. A stale or empty
table shows up here instead of in a wrong answer.

    python3 -m market_analytics.tools.quality_views --views
    python3 -m market_analytics.tools.quality_views --refresh
    python3 -m market_analytics.tools.quality_views --views --refresh
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
IST = ZoneInfo("Asia/Kolkata")

VIEWS: dict[str, str] = {
    "v_latest_price": """
        SELECT p.symbol, p.trade_date AS latest_date, p.close, p.volume
        FROM daily_prices p
        JOIN (
            SELECT symbol, MAX(trade_date) AS d
            FROM daily_prices GROUP BY symbol
        ) m ON m.symbol = p.symbol AND m.d = p.trade_date
    """,
    "v_latest_rank": """
        SELECT h.snapshot_date, h.model, h.symbol, h.rank, h.score,
               h.momentum_status, h.close
        FROM momentum_rank_history h
        JOIN (
            SELECT model, MAX(snapshot_date) AS s
            FROM momentum_rank_history GROUP BY model
        ) m ON m.model = h.model AND m.s = h.snapshot_date
    """,
    "v_symbol_news": """
        SELECT 'trendlyne' AS source, post_id, title, summary, url,
               published_at_utc, trim(part.value) AS symbol
        FROM trendlyne_news,
             json_each('["' || replace(COALESCE(symbols, ''), ',', '","') || '"]') AS part
        WHERE COALESCE(symbols, '') <> '' AND trim(part.value) <> ''
        UNION ALL
        SELECT 'twitter', post_id, NULL, summary, url,
               published_at_utc, trim(part.value)
        FROM twitter_news,
             json_each('["' || replace(COALESCE(symbols, ''), ',', '","') || '"]') AS part
        WHERE COALESCE(symbols, '') <> '' AND trim(part.value) <> ''
        UNION ALL
        SELECT 'telegram', post_id, NULL, summary, url,
               published_at_utc, trim(part.value)
        FROM telegram_news,
             json_each('["' || replace(COALESCE(symbols, ''), ',', '","') || '"]') AS part
        WHERE COALESCE(symbols, '') <> '' AND trim(part.value) <> ''
    """,
}

# table: (date column, allowed days behind the newest price day)
CHECKS: dict[str, tuple[str | None, int]] = {
    "daily_prices": ("trade_date", 0),
    "index_daily_prices": ("trade_date", 0),
    "momentum_rank_history": ("snapshot_date", 3),
    "growth_scores": ("snapshot_date", 3),
    "rank_forward_outcomes": ("snapshot_date", 10),
    "trendlyne_news": ("published_at_utc", 3),
    "twitter_news": ("published_at_utc", 3),
    "telegram_news": ("published_at_utc", 3),
    "news_signals": ("signal_date", 3),
    "news_alerts": ("published_at_utc", 7),
    "value_factor_scores": ("snapshot_date", 3),
    "stock_data_issues": (None, 0),
    "nse_search_index": (None, 0),
}


def create_views(db: sqlite3.Connection) -> list[str]:
    created = []
    for name, query in VIEWS.items():
        db.execute(f"DROP VIEW IF EXISTS {name}")
        db.execute(f"CREATE VIEW {name} AS {query}")
        created.append(name)
    db.execute("DROP VIEW IF EXISTS v_data_quality")
    db.execute(
        """CREATE VIEW v_data_quality AS
           SELECT * FROM data_quality
           WHERE run_at = (SELECT MAX(run_at) FROM data_quality)"""
    )
    created.append("v_data_quality")
    db.commit()
    return created


def ensure_quality_table(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS data_quality (
            run_at TEXT NOT NULL,
            table_name TEXT NOT NULL,
            rows INTEGER,
            latest_date TEXT,
            stale_days INTEGER,
            allowed_days INTEGER,
            status TEXT NOT NULL,
            note TEXT,
            PRIMARY KEY (run_at, table_name)
        )"""
    )
    db.commit()


def _days_behind(latest: str | None, frontier: str | None) -> int | None:
    if not latest or not frontier:
        return None
    try:
        newer = date.fromisoformat(frontier[:10])
        older = date.fromisoformat(latest[:10])
    except ValueError:
        return None
    # News can be newer than the last price day. That is not stale.
    return max(0, (newer - older).days)


def refresh(db: sqlite3.Connection) -> dict[str, Any]:
    ensure_quality_table(db)
    run_at = datetime.now(IST).isoformat(timespec="seconds")
    frontier = db.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()[0]

    results: list[dict[str, Any]] = []
    for table, (date_col, allowed) in CHECKS.items():
        row: dict[str, Any] = {
            "table_name": table,
            "rows": None,
            "latest_date": None,
            "stale_days": None,
            "allowed_days": allowed,
            "status": "missing",
            "note": None,
        }
        try:
            row["rows"] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        except sqlite3.Error:
            row["note"] = "table does not exist"
            results.append(row)
            continue
        if row["rows"] == 0:
            row["status"] = "empty"
        elif date_col:
            try:
                latest = db.execute(f"SELECT MAX({date_col}) FROM {table}").fetchone()[0]
                row["latest_date"] = latest
                stale = _days_behind(latest, frontier)
                row["stale_days"] = stale
                if stale is None:
                    row["status"] = "ok"
                elif stale > allowed:
                    row["status"] = "stale"
                else:
                    row["status"] = "ok"
            except sqlite3.Error as error:
                row["status"] = "error"
                row["note"] = str(error)
        else:
            row["status"] = "ok"
        results.append(row)

        db.execute(
            """INSERT INTO data_quality(
                run_at, table_name, rows, latest_date, stale_days,
                allowed_days, status, note
            ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                run_at, row["table_name"], row["rows"], row["latest_date"],
                row["stale_days"], row["allowed_days"], row["status"],
                row["note"],
            ),
        )
    db.commit()

    counts: dict[str, int] = {}
    for row in results:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {"run_at": run_at, "price_frontier": frontier, "tables": len(results),
            "by_status": counts}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--views", action="store_true", help="Create or replace the views")
    parser.add_argument("--refresh", action="store_true", help="Fill data_quality")
    args = parser.parse_args()
    if not (args.views or args.refresh):
        parser.print_help()
        return
    db = sqlite3.connect(args.database, timeout=120)
    try:
        if args.views:
            print({"views": create_views(db)})
        if args.refresh:
            print(json.dumps(refresh(db), indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
