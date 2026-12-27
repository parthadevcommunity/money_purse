"""Find the right NSE symbol for a partial name or a small typo.

The lookup tries, in order: an exact symbol, a symbol prefix, a symbol
part, a company name match, and then a fuzzy (spelling) match. It
returns several candidates with a score, so the caller can show the
alternatives.

    python3 -m market_analytics.tools.symbol_lookup relatnce
"""

from __future__ import annotations

import argparse
import sqlite3
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"

METHOD_LABELS = {
    "exact": "exact symbol",
    "symbol_prefix": "symbol starts with the query",
    "symbol_part": "symbol contains the query",
    "alias": "alias match",
    "company_prefix": "company name starts with the query",
    "company_part": "company name contains the query",
    "fuzzy": "close spelling",
}


def _rows(db: sqlite3.Connection) -> list[tuple[str, str, str]]:
    try:
        return db.execute(
            "SELECT symbol, COALESCE(company, ''), COALESCE(aliases, '') "
            "FROM nse_search_index"
        ).fetchall()
    except sqlite3.Error:
        return []


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def resolve(query: str, db: sqlite3.Connection, limit: int = 5) -> list[dict[str, Any]]:
    """Return the best symbol matches for ``query``, best first."""
    q = " ".join((query or "").split())
    if not q:
        return []
    q_up = q.upper()
    q_low = q.lower()
    found: dict[str, dict[str, Any]] = {}

    def add(symbol: str, company: str, method: str, score: float) -> None:
        if not symbol:
            return
        current = found.get(symbol)
        if current is None or score > current["score"]:
            found[symbol] = {
                "symbol": symbol,
                "company": company or None,
                "method": method,
                "method_label": METHOD_LABELS.get(method, method),
                "score": round(score, 3),
            }

    rows = _rows(db)
    for symbol, company, aliases in rows:
        sym = (symbol or "").strip().upper()
        comp = " ".join((company or "").split())
        comp_low = comp.lower()
        alias_keys = {
            " ".join(part.split()).lower()
            for part in str(aliases or "").replace(";", ",").split(",")
            if part.strip()
        }

        if sym == q_up:
            add(sym, comp, "exact", 1.0)
            continue
        if q_low in alias_keys and q_low != sym.lower():
            add(sym, comp, "alias", 0.9)
        if sym.startswith(q_up) and len(q_up) >= 2:
            add(sym, comp, "symbol_prefix", 0.85 - 0.1 * (len(sym) - len(q_up)) / 10)
        elif q_up in sym and len(q_up) >= 3:
            add(sym, comp, "symbol_part", 0.75)
        if comp_low.startswith(q_low) and len(q_low) >= 3:
            add(sym, comp, "company_prefix", 0.8)
        elif q_low in comp_low and len(q_low) >= 3:
            add(sym, comp, "company_part", 0.7)

        # Spelling match. Short queries match too much, so require length.
        if len(q_up) >= 3:
            sym_score = _ratio(q_up, sym)
            if sym_score >= 0.7:
                add(sym, comp, "fuzzy", 0.6 * sym_score)
        if len(q_low) >= 5 and comp_low:
            name_score = _ratio(q_low, comp_low)
            if name_score >= 0.75:
                add(sym, comp, "fuzzy", 0.55 * name_score)
            # Also compare against the first two words of the name.
            first_words = " ".join(comp_low.split()[:2])
            if first_words and first_words != comp_low:
                word_score = _ratio(q_low, first_words)
                if word_score >= 0.8:
                    add(sym, comp, "fuzzy", 0.5 * word_score)
        # Compare against single words of the name, so "conslt" finds a
        # company with "Consultancy" in its name.
        if len(q_low) >= 4:
            for word in comp_low.split():
                if len(word) < 5:
                    continue
                word_score = _ratio(q_low, word)
                if word_score >= 0.8:
                    add(sym, comp, "fuzzy", 0.5 * word_score)
                elif (
                    word.startswith(q_low[:3])
                    and len(word) >= len(q_low)
                ):
                    # A short form of a long word, for example "conslt"
                    # against "consultancy". Compare equal-length parts.
                    head_score = _ratio(q_low, word[: len(q_low)])
                    if head_score >= 0.75:
                        # The whole word breaks ties, so "conslt" picks
                        # Consultancy over Construction.
                        score = 0.6 * head_score + 0.2 * word_score
                        add(sym, comp, "fuzzy", score)

    # Drop weak guesses: a wrong symbol is worse than no symbol.
    ranked = sorted(
        (item for item in found.values() if item["score"] >= 0.5),
        key=lambda item: (-item["score"], len(item["symbol"]), item["symbol"]),
    )
    return ranked[:limit]


def best_symbol(query: str, db: sqlite3.Connection) -> dict[str, Any] | None:
    matches = resolve(query, db, limit=1)
    return matches[0] if matches else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="Part of a symbol, a name, or a close spelling")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    db = sqlite3.connect(args.database, timeout=30)
    try:
        matches = resolve(args.query, db, limit=args.limit)
    finally:
        db.close()
    if not matches:
        print("No match.")
        return
    for match in matches:
        print(
            f"{match['symbol']:<14} {match['score']:.3f}  "
            f"{match['method_label']:<32} {match['company'] or ''}"
        )


if __name__ == "__main__":
    main()
