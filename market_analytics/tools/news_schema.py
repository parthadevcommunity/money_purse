"""Shared news helpers: time normalization, summaries, and symbol tags.

The news tables were created with different column sets and date formats.
This module adds one common set of columns to each table:

- ``published_at_utc``: ISO 8601 UTC, used for sorting and joins.
- ``symbols``: comma-separated NSE tickers linked to the post.
- ``summary``: short text for fast display and search.
- ``source``: ``trendlyne``, ``twitter``, or ``telegram``.
- ``fetch_status``: ``ok``, ``partial``, or ``error``.
- ``fetch_error``: the error text, when a fetch failed.

Run the migration once:

    python3 -m market_analytics.tools.news_schema --migrate
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from dateutil import parser as date_parser

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc

NEW_COLUMNS = {
    "published_at_utc": "TEXT",
    "symbols": "TEXT",
    "summary": "TEXT",
    "source": "TEXT",
    "fetch_status": "TEXT",
    "fetch_error": "TEXT",
}


def ensure_news_columns(db: sqlite3.Connection, table: str) -> None:
    """Add the common news columns to ``table`` when missing."""
    existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    for name, kind in NEW_COLUMNS.items():
        if name not in existing:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
    db.commit()


def _strip_tz_label(value: str) -> str:
    value = re.sub(r"\s*\((?:IST|UTC)\)\s*$", "", value, flags=re.I)
    value = re.sub(r"\s+(?:IST|UTC)\s*$", "", value, flags=re.I)
    return value.strip()


def to_utc_iso(value: object, default_tz=IST) -> str | None:
    """Convert a news timestamp to ISO 8601 UTC, or return None."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None

    # Nitter title format: "Dec 24, 2026 · 3:15 AM UTC".
    match = re.match(
        r"(\w{3})\s+(\d{1,2}),?\s+(\d{4})\s*·\s*"
        r"(\d{1,2}):(\d{2})\s*(AM|PM)\s*UTC\s*$",
        raw,
        re.I,
    )
    if match:
        mon, day, year, hour, minute, ampm = match.groups()
        try:
            dt = datetime.strptime(
                f"{day} {mon} {year} {hour}:{minute} {ampm}",
                "%d %b %Y %I:%M %p",
            )
            return dt.replace(tzinfo=UTC).astimezone(UTC).isoformat(
                timespec="seconds"
            )
        except ValueError:
            pass

    upper = raw.upper()
    if upper.endswith("UTC") or upper.endswith("Z"):
        tz = UTC
    elif "IST" in upper:
        tz = IST
    else:
        tz = None

    text = _strip_tz_label(raw)
    # Some sources use a middle dot between the date and the time.
    text = text.replace("·", " ").replace("•", " ")
    text = re.sub(r"\s+", " ", text).strip()

    # ISO 8601 with or without an offset.
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz or default_tz)
        return dt.astimezone(UTC).isoformat(timespec="seconds")
    except ValueError:
        pass

    # Free-form dates such as "22 Jun, 2026  3:27 PM".
    try:
        dt = date_parser.parse(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz or default_tz)
        return dt.astimezone(UTC).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        return None


def make_summary(text: object, title: object = None, limit: int = 300) -> str | None:
    """Return a short summary from the body, or the title."""
    for candidate in (text, title):
        if isinstance(candidate, str) and candidate.strip():
            clean = re.sub(r"\s+", " ", candidate).strip()
            if len(clean) > limit:
                return clean[:limit].rstrip() + "…"
            return clean
    return None


class SymbolTagger:
    """Map free text and stock hints to NSE symbols."""

    def __init__(self, db: sqlite3.Connection):
        self.symbols: set[str] = set()
        self.name_to_symbol: dict[str, str] = {}
        self.company_terms: list[tuple[str, str]] = []
        try:
            rows = db.execute(
                "SELECT symbol, company, aliases FROM nse_search_index"
            ).fetchall()
        except sqlite3.Error:
            rows = []
        for symbol, company, aliases in rows:
            sym = (symbol or "").strip().upper()
            if not sym:
                continue
            self.symbols.add(sym)
            for name in (company, aliases):
                if not name:
                    continue
                key = re.sub(r"\s+", " ", str(name)).strip().lower()
                if not key:
                    continue
                self.name_to_symbol.setdefault(key, sym)
                terms = {key}
                # Also match the company name without a legal suffix.
                short = re.sub(
                    r"\b(?:limited|ltd|inc|corp|corporation|company|co)\b\.?",
                    "",
                    key,
                ).strip(" .,-")
                if short:
                    terms.add(short)
                first_two = " ".join(key.split()[:2])
                if len(first_two) >= 6:
                    terms.add(first_two)
                for term in terms:
                    # Only multi-word names reduce false positives such as
                    # "Morgan Stanley" matching the symbol STANLEY.
                    if len(term) >= 10 and " " in term:
                        self.company_terms.append((term, sym))
        self.company_terms.sort(key=lambda item: len(item[0]), reverse=True)

    def tag(self, text: object = None, hint: object = None) -> str:
        found: set[str] = set()
        if isinstance(hint, str) and hint.strip():
            key = re.sub(r"\s+", " ", hint).strip().lower()
            mapped = self.name_to_symbol.get(key)
            if not mapped:
                short_hint = re.sub(
                    r"\b(?:limited|ltd|inc|corp|corporation|company|co)\b\.?",
                    "",
                    key,
                ).strip(" .,-")
                mapped = self.name_to_symbol.get(short_hint)
            if mapped:
                found.add(mapped)
            for token in re.findall(r"[A-Za-z0-9&.\-]{2,20}", hint):
                if token.isupper() and token.upper() in self.symbols:
                    found.add(token.upper())
        if isinstance(text, str) and text.strip():
            for token in re.findall(r"[A-Za-z0-9&.\-]{2,20}", text):
                if token.isupper() and token.upper() in self.symbols:
                    found.add(token.upper())
            low = text.lower()
            for term, sym in self.company_terms:
                if term in low:
                    found.add(sym)
        return ",".join(sorted(found))


def _text_expr(table: str) -> str:
    if table == "trendlyne_news":
        return "COALESCE(content, '')"
    return "COALESCE(text, '')"


def _title_expr(table: str) -> str:
    if table == "trendlyne_news":
        return "COALESCE(title, '')"
    return "''"


def _hint_expr(table: str) -> str:
    if table == "trendlyne_news":
        return "COALESCE(author, '')"
    if table == "twitter_news":
        return "COALESCE(author, handle, '')"
    return "COALESCE(author, channel, '')"


def migrate_table(db: sqlite3.Connection, table: str, source: str) -> int:
    """Backfill the common columns for one news table."""
    ensure_news_columns(db, table)
    tagger = SymbolTagger(db)
    text_expr = _text_expr(table)
    title_expr = _title_expr(table)
    hint_expr = _hint_expr(table)
    rows = db.execute(
        f"SELECT post_id, {text_expr}, {title_expr}, {hint_expr}, "
        f"published_at, symbols, published_at_utc FROM {table}"
    ).fetchall()
    changed = 0
    for post_id, body, title, hint, published_at, symbols, published_utc in rows:
        body = body or ""
        new_utc = to_utc_iso(published_at) or published_utc
        new_symbols = tagger.tag(f"{title} {body}", hint)
        new_summary = make_summary(body, title)
        new_status = "ok" if body.strip() else "partial"
        db.execute(
            f"""UPDATE {table}
                SET published_at_utc=?, symbols=?, summary=?, source=?,
                    fetch_status=COALESCE(fetch_status, ?)
                WHERE post_id=?""",
            (new_utc, new_symbols or None, new_summary, source, new_status, post_id),
        )
        changed += 1
    db.commit()
    return changed


def migrate(database: Path = DEFAULT_DATABASE) -> dict[str, int]:
    db = sqlite3.connect(database, timeout=60)
    try:
        result = {
            "trendlyne_news": migrate_table(db, "trendlyne_news", "trendlyne"),
            "twitter_news": migrate_table(db, "twitter_news", "twitter"),
            "telegram_news": migrate_table(db, "telegram_news", "telegram"),
        }
    finally:
        db.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument(
        "--migrate",
        action="store_true",
        help="Add columns and backfill existing rows",
    )
    args = parser.parse_args()
    if args.migrate:
        print(migrate(args.database))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
