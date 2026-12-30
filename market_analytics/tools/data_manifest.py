"""Write docs/data-manifest.json: what each table holds and how fresh it is.

Every table gets one entry: the grain (what one row means), the key, the
date column, the date range, and the row count. This makes a stale or
empty table easy to see before a person trusts an answer.

    python3 -m market_analytics.tools.data_manifest
    python3 -m market_analytics.tools.data_manifest --database other.sqlite3
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
OUTPUT = ROOT / "docs" / "data-manifest.json"
IST = ZoneInfo("Asia/Kolkata")

# table: (grain, key, date column)
TABLE_SPECS: dict[str, tuple[str, str, str | None]] = {
    "daily_prices": ("one row per symbol per trade day", "symbol, trade_date", "trade_date"),
    "index_daily_prices": ("one row per index per day", "index, trade_date", "trade_date"),
    "momentum_rank_history": (
        "one row per snapshot, model and symbol",
        "snapshot_date, model, symbol",
        "snapshot_date",
    ),
    "momentum_scan_runs": ("one row per momentum scan run", "run id", None),
    "momentum_scan_results": ("one row per run and symbol", "run, symbol", None),
    "rank_forward_outcomes": (
        "one row per snapshot, model, symbol and horizon",
        "snapshot_date, model, symbol, horizon",
        "snapshot_date",
    ),
    "rank_evaluation_runs": ("one row per backtest run", "run id", None),
    "growth_scores": ("one row per snapshot and symbol", "snapshot_date, symbol", "snapshot_date"),
    "growth_financials": ("one row per symbol and period", "symbol, period", None),
    "growth_refresh_log": ("one row per growth refresh", "run id", None),
    "fundamentals_snapshot": ("one row per symbol and snapshot", "symbol, snapshot", None),
    "market_cap_categories": ("one row per symbol and day", "symbol, date", None),
    "stock_classifications": ("one row per symbol", "symbol", None),
    "stock_data_issues": ("one open issue per symbol", "issue id", None),
    "fii_holdings": ("one row per symbol and period", "symbol, period", None),
    "macro_indicator_observations": (
        "one row per indicator and date",
        "indicator, date",
        None,
    ),
    "macro_factor_decisions": ("one row per decision date", "date", None),
    "macro_refresh_log": ("one row per macro refresh", "run id", None),
    "trendlyne_news": ("one row per Trendlyne post", "post_id", "published_at_utc"),
    "twitter_news": ("one row per tweet", "post_id", "published_at_utc"),
    "telegram_news": ("one row per Telegram message", "post_id", "published_at_utc"),
    "news_signals": (
        "one row per symbol per day",
        "signal_date, symbol",
        "signal_date",
    ),
    "news_alerts": ("one row per post and symbol", "post_id, symbol", "published_at_utc"),
    "nse_search_index": ("one row per NSE symbol", "symbol", None),
    "value_stock_universe": ("one row per symbol in the value universe", "symbol", None),
    "value_factor_scores": (
        "one row per snapshot and symbol",
        "snapshot_date, symbol",
        "snapshot_date",
    ),
    "value_financials": ("one row per symbol and NSE filing",
                          "symbol, period_end, filing_date, statement_basis, source_url",
                          "filing_date"),
    "value_metric_snapshots": ("one row per symbol and snapshot date",
                              "snapshot_date, symbol", "snapshot_date"),
    "app_metadata": ("key and value settings", "key", None),
    "sync_state": ("one row per job", "job", None),
    "index_constituents": (
        "one row per index, snapshot date and symbol",
        "index_name, snapshot_date, symbol", "snapshot_date",
    ),
    "concall_transcripts": (
        "one row per symbol, quarter end and source with full transcript text",
        "symbol, quarter_end, source", "fetched_at",
    ),
    "concall_chunks": (
        "one chunk of a concall transcript with metadata and embedding",
        "id", "created_at",
    ),
    "concall_chunk_fts": (
        "one row per concall chunk in the full-text keyword index",
        "chunk_id", None,
    ),
    "concall_embedding_runs": (
        "one chunking and embedding run",
        "id", "started_at",
    ),
    "concall_rag_queries": (
        "one question asked to concall RAG with retrieved hits and answer",
        "id", "asked_at",
    ),
    "concall_segments": (
        "one speaker turn in a concall transcript",
        "concall_id, seq", "parsed_at",
    ),
    "concall_qa": (
        "one analyst question and the management answer that follows",
        "concall_id, seq", "parsed_at",
    ),
    "quarterly_results": (
        "one row per symbol and quarter end (Consolidated preferred, INR crore)",
        "symbol, quarter_end", "quarter_end",
    ),
    "concall_qa_labels": (
        "one label per concall analyst question and answer",
        "concall_id, seq", "labeled_at",
    ),
    "concall_commitments": (
        "one forward-looking management commitment with a quote",
        "id", "extracted_at",
    ),
    "concall_topic_stance": (
        "one topic stance per concall",
        "concall_id, topic", "extracted_at",
    ),
    "concall_summary": (
        "one overall tone summary per concall",
        "concall_id", "generated_at",
    ),
    "concall_ask_log": (
        "one question asked with the concall_ai ask command",
        "id", "asked_at",
    ),
    "db_query_log": (
        "one question asked with the db_ask tool",
        "id", "asked_at",
    ),
    "screener_snapshots": (
        "one fetch of a company page from Screener.in",
        "id", "fetched_at",
    ),
    "screener_metrics": (
        "one metric value for a company, statement, and period from Screener.in",
        "symbol, statement, period, metric", "fetched_at",
    ),
}

SKIP_PREFIXES = ("sqlite_", "nse_search_fts", "concall_chunk_fts_")


def _table_rows(db: sqlite3.Connection) -> list[str]:
    rows = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    return [
        name
        for (name,) in rows
        if not name.startswith(SKIP_PREFIXES) and name != "nse_search_fts"
    ]


def build_manifest(database: Path | str = DEFAULT_DATABASE) -> dict[str, Any]:
    db = sqlite3.connect(database, timeout=60)
    tables: list[dict[str, Any]] = []
    try:
        for name in _table_rows(db):
            grain, key, date_col = TABLE_SPECS.get(
                name, ("not documented yet", "not documented", None)
            )
            entry: dict[str, Any] = {
                "table": name,
                "grain": grain,
                "key": key,
                "date_column": date_col,
            }
            try:
                entry["rows"] = db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            except sqlite3.Error as error:
                entry["rows"] = None
                entry["error"] = str(error)
                tables.append(entry)
                continue
            if date_col:
                columns = {row[1] for row in db.execute(f"PRAGMA table_info({name})")}
                if date_col in columns:
                    try:
                        low, high = db.execute(
                            f"SELECT MIN({date_col}), MAX({date_col}) FROM {name}"
                        ).fetchone()
                        entry["date_min"] = low
                        entry["date_max"] = high
                    except sqlite3.Error as error:
                        entry["error"] = str(error)
                else:
                    entry["error"] = f"date column {date_col} is absent"
            tables.append(entry)
    finally:
        db.close()

    size = Path(database).stat().st_size if Path(database).exists() else None
    return {
        "generated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "database": str(database),
        "database_bytes": size,
        "table_count": len(tables),
        "tables": tables,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    manifest = build_manifest(args.database)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2) + "\n")
    empty = [t["table"] for t in manifest["tables"] if t.get("rows") == 0]
    print(f"Wrote {args.output}")
    print(f"Tables: {manifest['table_count']}, empty: {len(empty)}")
    if empty:
        print("Empty tables: " + ", ".join(empty))


if __name__ == "__main__":
    main()
