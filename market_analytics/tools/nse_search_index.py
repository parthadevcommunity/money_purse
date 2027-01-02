"""Build and query a fast local search index for NSE tickers and company names.

The index lives in the project SQLite database. Common NSE ticker names are
normalised into a single partition (``NSE``) and the index is keyed on the
canonical symbol, with a full-text index on company name for fast search.
"""

from __future__ import annotations

import argparse
import re
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS nse_search_index (
            symbol TEXT PRIMARY KEY,
            company TEXT,
            sector TEXT,
            aliases TEXT,
            partition TEXT NOT NULL DEFAULT 'NSE',
            updated_at TEXT NOT NULL
        )"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_nse_search_company "
        "ON nse_search_index(company COLLATE NOCASE)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_nse_search_partition "
        "ON nse_search_index(partition, symbol)"
    )
    # Full-text index for fast name search.
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS nse_search_fts "
        "USING fts5(symbol, company, aliases, content='nse_search_index', "
        "content_rowid='rowid')"
    )
    db.commit()


def _rebuild_fts(db: sqlite3.Connection) -> None:
    db.execute("INSERT INTO nse_search_fts(nse_search_fts) VALUES('rebuild')")
    db.commit()


_LEGAL_WORDS = ("limited", "ltd", "inc", "corp", "corporation", "company", "co", "llp")


def _alias_variants(company: str, symbol: str) -> list[str]:
    """Generate search/tag aliases from a company name.

    Handles common variations: spaces, "Ltd" vs "Limited", short forms,
    leading "The", and the ticker itself.
    """
    out: list[str] = []
    if symbol:
        out.append(symbol)
    name = (company or "").strip()
    if not name:
        return out
    out.append(name)
    # Lower-case working copy.
    low = name.lower()
    # Without leading "The".
    if low.startswith("the "):
        out.append(name[4:].strip())
    # Without legal suffix.
    words = low.split()
    core = [w for w in words if w.strip(".,") not in _LEGAL_WORDS]
    if core and core != words:
        out.append(" ".join(core).title())
        # Also Title-Case original core words.
    # Short form: first two meaningful words.
    if len(core) >= 2:
        out.append(" ".join(core[:2]).title())
    if len(core) >= 1:
        out.append(core[0].title())
    # Collapse multiple spaces.
    out.append(re.sub(r"\s+", " ", name).strip())
    # Dedupe case-insensitively.
    seen = set()
    result = []
    for a in out:
        a = a.strip()
        if not a:
            continue
        key = a.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(a)
    return result


def build_index(db: sqlite3.Connection) -> dict[str, int]:
    """Populate the index from value_stock_universe (and classifications)."""
    ensure_schema(db)
    # Preserve LLM-generated aliases across rebuilds.
    existing_aliases: dict[str, str] = {}
    try:
        for sym, als in db.execute(
            "SELECT symbol, aliases FROM nse_search_index"
        ).fetchall():
            if als and als.strip() and als.strip() != sym:
                existing_aliases[sym] = als.strip()
    except sqlite3.Error:
        pass
    # Clear existing rows for a clean rebuild.
    db.execute("DELETE FROM nse_search_index")
    db.commit()

    # Pull company/sector data from value_stock_universe.
    rows = db.execute(
        "SELECT symbol, company, sector FROM value_stock_universe WHERE active=1"
    ).fetchall()
    sector_by_symbol: dict[str, str] = {}
    try:
        for sym, sector in db.execute(
            "SELECT symbol, sector FROM stock_classifications"
        ).fetchall():
            if sector:
                sector_by_symbol[sym] = sector
    except sqlite3.Error:
        pass

    inserted = 0
    now = _utc_now()
    for symbol, company, sector in rows:
        sym = (symbol or "").strip().upper()
        if not sym:
            continue
        sec = sector or sector_by_symbol.get(sym)
        # Generate aliases covering name variations (spaces, Ltd vs Limited, short
        # forms, leading "The"). Preserve any LLM/manual aliases already stored.
        generated = ", ".join(_alias_variants(company or "", sym))
        prev = existing_aliases.get(sym, "")
        if prev and prev != sym:
            aliases = prev + ", " + generated
        else:
            aliases = generated
        db.execute(
            """INSERT INTO nse_search_index(symbol, company, sector, aliases, partition, updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(symbol) DO UPDATE SET
                 company=excluded.company, sector=excluded.sector,
                 aliases=excluded.aliases, partition=excluded.partition,
                 updated_at=excluded.updated_at""",
            (sym, company, sec, aliases, "NSE", now),
        )
        inserted += 1
    # A few listed names are not in value_stock_universe (for example InvITs)
    # but still need to be searchable and taggable.
    manual_rows = (
        ("VERTIS", "Vertis Infrastructure Trust", "Infrastructure Investment Trust",
         "VERTIS, Vertis Infrastructure Trust, Highways Infrastructure Trust"),
    )
    for symbol, company, sector, aliases in manual_rows:
        db.execute(
            """INSERT INTO nse_search_index(symbol, company, sector, aliases, partition, updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(symbol) DO UPDATE SET
                 company=excluded.company, sector=excluded.sector,
                 aliases=excluded.aliases, partition=excluded.partition,
                 updated_at=excluded.updated_at""",
            (symbol, company, sector, aliases, "NSE", now),
        )
        inserted += 1
    db.commit()
    _rebuild_fts(db)
    return {"indexed": inserted}


def search(db: sqlite3.Connection, query: str, limit: int = 50) -> list[dict[str, Any]]:
    ensure_schema(db)
    q = (query or "").strip()
    if not q:
        return []
    # FTS match on company/aliases/symbol; fall back to LIKE for short queries.
    results: list[dict[str, Any]] = []
    try:
        if len(q) >= 2:
            rows = db.execute(
                """SELECT s.symbol, s.company, s.sector, s.aliases, s.partition
                   FROM nse_search_fts f
                   JOIN nse_search_index s ON s.rowid = f.rowid
                   WHERE nse_search_fts MATCH ?
                   ORDER BY rank
                   LIMIT ?""",
                (q + "*", limit),
            ).fetchall()
            for r in rows:
                results.append({
                    "symbol": r[0], "company": r[1], "sector": r[2],
                    "aliases": r[3], "partition": r[4],
                })
    except sqlite3.Error:
        results = []
    if not results:
        like = f"%{q}%"
        rows = db.execute(
            """SELECT symbol, company, sector, aliases, partition
               FROM nse_search_index
               WHERE symbol LIKE ? OR company LIKE ? OR aliases LIKE ?
               ORDER BY company COLLATE NOCASE
               LIMIT ?""",
            (like, like, like, limit),
        ).fetchall()
        for r in rows:
            results.append({
                "symbol": r[0], "company": r[1], "sector": r[2],
                "aliases": r[3], "partition": r[4],
            })
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--rebuild", action="store_true", help="Rebuild the index")
    parser.add_argument("--search", help="Run a search query and print results")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    try:
        ensure_schema(db)
        if args.rebuild:
            print(json.dumps(build_index(db), indent=2))
        if args.search:
            rows = search(db, args.search, args.limit)
            print(json.dumps(rows, indent=2, ensure_ascii=False))
        if not args.rebuild and not args.search:
            count = db.execute("SELECT COUNT(*) FROM nse_search_index").fetchone()[0]
            print(json.dumps({"indexed_rows": count}, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
