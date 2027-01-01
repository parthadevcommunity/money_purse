"""Record a manual news tag and feed it back to the LLM tagger.

Usage:
  python3 scripts/record_news_tag.py --table twitter_news --post-id 123 --symbols "TCS,INFY"

This updates the row's symbols, clears manual_tag_pending, and stores the
correction in news_tag_feedback so future LLM tagging passes can learn
from it as a few-shot example.
"""
from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "nse_stock_prices.sqlite3"
TABLES = {"trendlyne_news", "twitter_news", "telegram_news"}


def text_expr(table: str) -> str:
    if table == "trendlyne_news":
        return "COALESCE(title,'') || ' ' || COALESCE(content,'')"
    return "COALESCE(text,'')"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--table", required=True, choices=sorted(TABLES))
    parser.add_argument("--post-id", required=True)
    parser.add_argument("--symbols", required=True, help="Comma-separated NSE symbols")
    args = parser.parse_args()

    syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not syms:
        raise SystemExit("No symbols provided")

    db = sqlite3.connect(str(args.database), timeout=60)
    # ensure columns/table exist
    cols = {r[1] for r in db.execute(f"PRAGMA table_info({args.table})").fetchall()}
    if "manual_tag_pending" not in cols:
        db.execute(f"ALTER TABLE {args.table} ADD COLUMN manual_tag_pending INTEGER NOT NULL DEFAULT 0")
    db.execute(
        """CREATE TABLE IF NOT EXISTS news_tag_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            table_name TEXT NOT NULL,
            post_id TEXT NOT NULL,
            text TEXT,
            symbols TEXT NOT NULL,
            source TEXT DEFAULT 'manual',
            created_at TEXT NOT NULL
        )"""
    )

    text = db.execute(
        f"SELECT {text_expr(args.table)} FROM {args.table} WHERE post_id=?",
        (args.post_id,),
    ).fetchone()
    if text is None:
        raise SystemExit(f"post_id {args.post_id} not found in {args.table}")

    db.execute(
        f"UPDATE {args.table} SET symbols=?, manual_tag_pending=0 WHERE post_id=?",
        (",".join(syms), args.post_id),
    )
    db.execute(
        "INSERT INTO news_tag_feedback (table_name, post_id, text, symbols, source, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (args.table, args.post_id, text[0], ",".join(syms), "manual", datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")),
    )
    db.commit()
    db.close()
    print(f"Recorded manual tag for {args.table}/{args.post_id}: {','.join(syms)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
