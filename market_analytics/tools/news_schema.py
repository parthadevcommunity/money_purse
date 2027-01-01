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
    "manual_tag_pending": "INTEGER NOT NULL DEFAULT 0",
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
                return clean[:limit].rstrip()
            return clean
    return None


# Common English and finance words. A single-word company name that matches
# one of these words is not matched on its own, to avoid false tags.
COMMON_WORDS = {
    "focus", "global", "idea", "gold", "silver", "power", "steel", "finance",
    "capital", "energy", "tech", "auto", "bank", "money", "india", "indian",
    "prime", "first", "star", "sun", "unity", "supreme", "advance", "perfect",
    "national", "international", "general", "standard", "classic", "modern",
    "future", "vision", "pioneer", "rainbow", "blossom", "lotus", "shanti",
    "tamil", "north", "south", "east", "west", "new", "old", "big", "small",
    "good", "best", "super", "mega", "micro", "mini", "smart", "quick",
    "fast", "safe", "sure", "metro", "city", "urban", "rural", "green",
    "blue", "red", "white", "black", "royal", "crown", "king", "queen",
    "diamond", "pearl", "ruby", "coral", "wealth", "credit", "trust",
    "insurance", "housing", "securities", "markets", "market", "trading",
    "exports", "imports", "industries", "enterprises", "solutions", "systems",
    "services", "products", "plastics", "chemicals", "pharma", "textiles",
    "cement", "paper", "sugar", "foods", "food", "agro", "dairy", "hotels",
    "resorts", "media", "digital", "software", "computers", "telecom",
    "mobile", "airlines", "airports", "ports", "roads", "rail", "railway",
    "infra", "infrastructure", "construction", "engineering", "motors",
    "wheels", "tyres", "paints", "glass", "ceramics", "mining", "metals",
    "minerals", "aluminium", "copper", "zinc", "iron", "coal", "gas",
    "petroleum", "petro", "lubricants", "shree", "sri", "bharat", "hind",
    "hindi", "great", "nice", "better", "strong", "weak", "top", "total",
    "next", "high", "low", "open", "close", "stock", "stocks", "share",
    "shares", "board", "result", "results", "profit", "loss", "order",
    "orders", "deal", "deals", "news", "update", "report", "reports",
    "quarter",
}

_LEGAL_SUFFIX = re.compile(
    r"\b(?:limited|ltd|inc|corp|corporation|company|co)\b\.?"
)


def _normalize_name(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def _strip_legal(key: str) -> str:
    return _LEGAL_SUFFIX.sub("", key).strip(" .,-")


class SymbolTagger:
    """Map free text and stock hints to NSE symbols."""

    def __init__(self, db: sqlite3.Connection):
        self.symbols: set[str] = set()
        # Normalized full and short company names -> symbol.
        self.name_to_symbol: dict[str, str] = {}
        # Multi-word names matched as substrings in text.
        self.company_terms: list[tuple[str, str]] = []
        # Single-word names matched only when written with a capital letter.
        self.single_patterns: list[tuple[re.Pattern[str], str]] = []
        # First word of a company name -> symbol, only when it is unique.
        self.first_word_options: dict[str, set[str]] = {}
        self.first_word_to_symbol: dict[str, str] = {}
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
            names: list[str] = []
            if company:
                names.append(str(company))
            if aliases:
                for part in re.split(r"[;,|]", str(aliases)):
                    part = part.strip()
                    if part and part.upper() != sym:
                        names.append(part)
            for raw_name in names:
                full = _normalize_name(raw_name)
                if not full:
                    continue
                short = _strip_legal(full)
                base = re.sub(r"^the\s+", "", short) or short
                # Store the full name, the short name, and the name without
                # a leading "The", so hints like "Honasa Consumer" match
                # "Honasa Consumer Limited".
                for variant in (full, short, base):
                    if variant:
                        self.name_to_symbol.setdefault(variant, sym)
                if not base:
                    continue
                if " " in base:
                    if len(base) >= 8:
                        self.company_terms.append((base, sym))
                    first_word = base.split()[0]
                    if len(first_word) >= 5 and first_word not in COMMON_WORDS:
                        self.first_word_options.setdefault(
                            first_word, set()
                        ).add(sym)
                elif len(base) >= 5 and base not in COMMON_WORDS:
                    cap = base[:1].upper() + base[1:]
                    pattern = re.compile(
                        r"(?<![A-Za-z0-9])" + re.escape(cap) + r"(?![A-Za-z0-9])"
                    )
                    self.single_patterns.append((pattern, sym))
                    self.first_word_options.setdefault(base, set()).add(sym)
        # Short forms that do not appear in the official company name.
        manual_terms = (
            ("dr reddy", "DRREDDY"),
            ("dr reddy's", "DRREDDY"),
            ("dr reddys", "DRREDDY"),
            ("kwality wall", "KWIL"),
            ("kwality walls", "KWIL"),
            ("simplex infra", "SIMPLEXINF"),
            ("vertis", "VERTIS"),
            ("vertis infrastructure trust", "VERTIS"),
            ("highways infrastructure trust", "VERTIS"),
        )
        for term, symbol in manual_terms:
            if symbol in self.symbols:
                self.company_terms.append((term, symbol))
        self.company_terms = sorted(
            set(self.company_terms), key=lambda item: len(item[0]), reverse=True
        )
        self.single_patterns = sorted(
            set((p.pattern, sym) for p, sym in self.single_patterns),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        self.single_patterns = [
            (re.compile(pattern), sym) for pattern, sym in self.single_patterns
        ]
        self.first_word_to_symbol = {
            word: next(iter(syms))
            for word, syms in self.first_word_options.items()
            if len(syms) == 1
        }
        # List of (normalized name, symbol) for fuzzy matching of company hints.
        self._nse_name_list: list[tuple[str, str]] = []
        try:
            for symbol, company, aliases in db.execute(
                "SELECT symbol, company, aliases FROM nse_search_index"
            ).fetchall():
                if company:
                    self._nse_name_list.append(
                        (_normalize_name(company), (symbol or "").strip().upper())
                    )
        except sqlite3.Error:
            pass
        self.first_word_patterns = [
            (
                re.compile(
                    r"(?<![A-Za-z0-9])"
                    + re.escape(word[:1].upper() + word[1:])
                    + r"(?![A-Za-z0-9])"
                ),
                sym,
            )
            for word, sym in self.first_word_to_symbol.items()
        ]

    def _hint_symbols(self, hint: str) -> set[str]:
        found: set[str] = set()
        key = _normalize_name(hint)
        for token in re.findall(r"[A-Za-z0-9&.\-]{2,20}", hint):
            if token.isupper() and token.upper() in self.symbols:
                found.add(token.upper())
        if not key:
            return found
        key_no_the = re.sub(r"^the\s+", "", key)
        mapped = self.name_to_symbol.get(key) or self.name_to_symbol.get(
            _strip_legal(key)
        )
        if mapped:
            found.add(mapped)
            return found
        # Hint is the start of a company name: "Great Eastern" matches
        # "The Great Eastern Shipping Company Limited".
        prefix = key_no_the + " "
        prefix_matches = {
            sym
            for name, sym in self.name_to_symbol.items()
            if name.startswith(prefix)
        }
        if len(prefix_matches) == 1:
            found.add(next(iter(prefix_matches)))
            return found
        # Hint starts with a unique company word: "Alembic Pharma" matches
        # "Alembic Limited", "Dixon Tech" matches "Dixon Technologies".
        first_word = key_no_the.split()[0] if key_no_the else ""
        if len(first_word) >= 5 and first_word in self.first_word_to_symbol:
            found.add(self.first_word_to_symbol[first_word])
        # Fuzzy fallback for company hints that differ slightly in spelling.
        if not found and len(key_no_the) >= 6 and self._nse_name_list:
            import difflib
            candidates = [ns for ns in self._nse_name_list
                          if ns[0] and ns[0][0] == key_no_the[0]]
            if not candidates:
                candidates = self._nse_name_list
            names = [c[0] for c in candidates]
            matches = difflib.get_close_matches(key_no_the, names, n=1, cutoff=0.88)
            if matches:
                idx = names.index(matches[0])
                found.add(candidates[idx][1])
        return found

    def _text_symbols(self, text: str) -> set[str]:
        found: set[str] = set()
        for token in re.findall(r"[A-Za-z0-9&.\-]{2,20}", text):
            if token.isupper() and token.upper() in self.symbols:
                found.add(token.upper())
        low = text.lower()
        for term, sym in self.company_terms:
            if term in low:
                found.add(sym)
        for pattern, sym in self.single_patterns:
            if pattern.search(text):
                found.add(sym)
        for pattern, sym in self.first_word_patterns:
            if pattern.search(text):
                found.add(sym)
        return found

    def tag(self, text: object = None, hint: object = None) -> str:
        found: set[str] = set()
        if isinstance(hint, str) and hint.strip():
            found |= self._hint_symbols(hint)
        if isinstance(text, str) and text.strip():
            found |= self._text_symbols(text)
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


def _table_exists(db: sqlite3.Connection, table: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _is_market_wrap(title: object) -> bool:
    """True for generic market-wrap headlines that list many stocks."""
    text = str(title or "").lower().strip()
    # Market-wide wraps: headline starts with "Market ".
    if text.startswith("market "):
        return True
    # Digest posts that list several stocks under a generic title.
    digest_patterns = (
        "interesting stocks today",
        "stocks to watch",
        "stocks in focus",
        "top stocks",
        "stocks of the day",
    )
    for pat in digest_patterns:
        if pat in text:
            return True
    return False


def retag_untagged(db: sqlite3.Connection) -> dict[str, int]:
    """Fill ``symbols`` for rows that have no tag yet, using the current index."""
    tagger = SymbolTagger(db)
    result: dict[str, int] = {}
    for table in ("trendlyne_news", "twitter_news", "telegram_news", "exchange_announcements"):
        if not _table_exists(db, table):
            result[table] = 0
            continue
        if table == "exchange_announcements":
            rows = db.execute(
                "SELECT post_id, title, text, company, symbol "
                "FROM exchange_announcements "
                "WHERE symbols IS NULL OR trim(symbols)=''"
            ).fetchall()
            changed = 0
            for post_id, title, body, company, symbol in rows:
                tagged = tagger.tag(f"{title or ''} {body or ''}", company or symbol)
                if not tagged and symbol:
                    tagged = symbol
                if tagged:
                    db.execute(
                        "UPDATE exchange_announcements SET symbols=? WHERE post_id=?",
                        (tagged, post_id),
                    )
                    changed += 1
            result[table] = changed
            continue
        flag_clause = ""
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
        if "manual_tag_pending" in cols:
            flag_clause = " AND (manual_tag_pending IS NULL OR manual_tag_pending=0)"
        rows = db.execute(
            f"SELECT post_id, {_text_expr(table)}, {_title_expr(table)}, "
            f"{_hint_expr(table)} FROM {table} "
            f"WHERE (symbols IS NULL OR trim(symbols)='')" + flag_clause
        ).fetchall()
        changed = 0
        for post_id, body, title, hint in rows:
            if table == "trendlyne_news" and _is_market_wrap(title):
                tagged = tagger.tag(title or "", hint)
            else:
                tagged = tagger.tag(f"{title or ''} {body or ''}", hint)
            if tagged:
                db.execute(
                    f"UPDATE {table} SET symbols=? WHERE post_id=?",
                    (tagged, post_id),
                )
                changed += 1
        result[table] = changed
    db.commit()
    return result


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
    parser.add_argument(
        "--retag",
        action="store_true",
        help="Add symbols to rows that have no tag, using the current index",
    )
    args = parser.parse_args()
    if args.migrate:
        print(migrate(args.database))
    if args.retag:
        db = sqlite3.connect(args.database, timeout=60)
        try:
            print(retag_untagged(db))
        finally:
            db.close()
    if not args.migrate and not args.retag:
        parser.print_help()


if __name__ == "__main__":
    main()
