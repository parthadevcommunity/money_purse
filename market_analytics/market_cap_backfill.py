"""Fill symbols the AMFI market-cap snapshot leaves without a category.

The bundled AMFI reference (``data/reference/amfi_market_cap_2026-06.csv``)
lists 5,427 companies but only 2,290 with an NSE symbol; the rest carry ``-``.
Any symbol outside that list is published as ``Unclassified`` on the Value,
Growth and Momentum pages.

This backfill only ever adds rows, never rewrites an AMFI category:

1. AMFI rows stored under ``-`` are matched back to a symbol by company name.
2. Remaining symbols are banded from Yahoo's ``marketCap`` (cached in
   ``yahoo_fundamentals_history``, optionally fetched live), using the AMFI
   cut-offs implied by that same reference: the 100th largest company is the
   Large Cap floor and the 250th is the Mid Cap floor.
3. Rights entitlements (``-RE`` suffixes) inherit the band of the parent symbol
   already stored, since they trade the same underlying company.
4. Symbols with neither an AMFI row nor a Yahoo market cap (recent IPOs and SME
   listings) are recorded as Small Cap, which they sit far below the Mid Cap
   floor of roughly Rs 33,600 Cr. The ``source`` column marks every row as
   AMFI, Yahoo, a parent band, or this documented assumption so the estimate
   stays auditable.

Blank sector classifications are filled in the same run from cached Yahoo
sector data, so one pass closes both classification gaps.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import datetime, timezone

import pandas as pd

from market_analytics import PROJECT_ROOT

DATABASE_PATH = PROJECT_ROOT / "nse_stock_prices.sqlite3"
MARKET_CAP_CSV = PROJECT_ROOT / "data" / "reference" / "amfi_market_cap_2026-06.csv"
AMFI_AS_OF = "2026-06-30"
AMFI_SOURCE = "AMFI 2026-06-30"
ASSUMED_SOURCE = "Assumed Small Cap (no AMFI row or Yahoo market cap)"

COMPANY_NOISE = re.compile(
    r"\b(ltd|limited|the|co|company|corporation|corp|pvt|private|india|indian|"
    r"industries|industry|enterprises|enterprise)\b"
)


def normalize_company(name: str) -> str:
    text = re.sub(r"[^a-z0-9 ]", " ", str(name).lower())
    return re.sub(r"\s+", " ", COMPANY_NOISE.sub(" ", text)).strip()


def _amfi_reference() -> tuple[dict[str, dict], dict[str, dict], float, float]:
    """Return rows keyed by symbol, rows keyed by normalized company name, and the
    Large Cap / Mid Cap market-cap floors in Rs crore."""
    frame = pd.read_csv(MARKET_CAP_CSV).fillna("")
    frame["NSE Symbol"] = frame["NSE Symbol"].astype(str).str.strip().str.upper()
    frame["Category"] = frame["Category"].astype(str).str.strip()
    frame = frame[(frame["Category"] != "") & (frame["NSE Symbol"] != "-")]
    ranked = pd.read_csv(MARKET_CAP_CSV).fillna("").sort_values(
        "Average Market Cap (Rs Cr)", ascending=False
    ).reset_index(drop=True)
    large_floor = float(ranked.loc[99, "Average Market Cap (Rs Cr)"])
    mid_floor = float(ranked.loc[249, "Average Market Cap (Rs Cr)"])

    by_symbol = {
        row["NSE Symbol"]: {
            "company": str(row["Company"]).strip(),
            "category": row["Category"],
            "average_market_cap": float(row["Average Market Cap (Rs Cr)"]),
        }
        for _, row in frame.iterrows()
    }

    unsymbolled = pd.read_csv(MARKET_CAP_CSV).fillna("")
    unsymbolled = unsymbolled[unsymbolled["NSE Symbol"].astype(str).str.strip() == "-"]
    by_name: dict[str, dict] = {}
    for _, row in unsymbolled.iterrows():
        key = normalize_company(row["Company"])
        if key:
            by_name.setdefault(key, {
                "company": str(row["Company"]).strip(),
                "category": str(row["Category"]).strip(),
                "average_market_cap": float(row["Average Market Cap (Rs Cr)"]),
            })
    return by_symbol, by_name, large_floor, mid_floor


def _company_names(connection) -> dict[str, str]:
    names = {
        symbol: company
        for symbol, company in connection.execute(
            "SELECT symbol, company FROM value_stock_universe WHERE company IS NOT NULL"
        )
    }
    for symbol, company in connection.execute(
        "SELECT symbol, company FROM market_cap_categories WHERE company IS NOT NULL"
    ):
        names.setdefault(symbol, company)
    return names


def _yahoo_info(connection) -> dict[str, dict]:
    latest = connection.execute(
        """
        SELECT symbol, raw_payload_json, fetched_at
        FROM yahoo_fundamentals_history h
        WHERE fetched_at = (SELECT MAX(fetched_at) FROM yahoo_fundamentals_history
                            WHERE symbol = h.symbol)
        """
    )
    info: dict[str, dict] = {}
    for symbol, payload, fetched_at in latest:
        try:
            info[symbol] = {"info": json.loads(payload).get("info") or {}, "fetched_at": fetched_at}
        except (TypeError, ValueError):
            continue
    return info


def _ensure_source_column(connection) -> None:
    """Add the provenance column the backfill writes, backfilling existing rows."""
    columns = {row[1] for row in connection.execute("PRAGMA table_info(market_cap_categories)")}
    if "source" in columns:
        return
    connection.execute("ALTER TABLE market_cap_categories ADD COLUMN source TEXT")
    connection.execute(
        "UPDATE market_cap_categories SET source = CASE "
        "WHEN as_of = ? THEN ? ELSE 'Yahoo marketCap ' || as_of END "
        "WHERE source IS NULL",
        (AMFI_AS_OF, AMFI_SOURCE),
    )
    connection.commit()


def _fetch_live_market_caps(symbols: list[str]) -> dict[str, float]:
    import yfinance as yf

    caps: dict[str, float] = {}
    for symbol in symbols:
        try:
            market_cap = yf.Ticker(f"{symbol}.NS").info.get("marketCap")
        except Exception as error:  # noqa: BLE001 - keep the remaining symbols moving
            print(f"  {symbol}: {type(error).__name__}: {error}")
            continue
        if isinstance(market_cap, (int, float)) and market_cap > 0:
            caps[symbol] = float(market_cap)
    return caps


def backfill_sector_classifications(*, dry_run: bool = False) -> dict:
    """Fill blank ``stock_classifications`` rows from cached Yahoo sector data.

    The scanner caches a classification the first time it sees a symbol, so a
    failed lookup left the row permanently blank. Only blanks are touched.
    """
    from market_analytics.publishing.publish_rank_history import SECTOR_INDEXES

    connection = sqlite3.connect(DATABASE_PATH)
    try:
        blanks = [
            row[0]
            for row in connection.execute(
                "SELECT symbol FROM stock_classifications "
                "WHERE sector IS NULL OR TRIM(COALESCE(sector, '')) = ''"
            )
        ]
        yahoo = _yahoo_info(connection)
        today = datetime.now(timezone.utc).date().isoformat()
        parents = {
            row[0]: (row[1], row[2])
            for row in connection.execute(
                "SELECT symbol, sector, sector_index FROM stock_classifications "
                "WHERE sector IS NOT NULL AND TRIM(COALESCE(sector, '')) <> ''"
            )
        }
        try:
            from market_analytics.momentum.new_code_transcipt_load_only import MANUAL_SECTOR_CLASSIFICATIONS
        except Exception:  # noqa: BLE001 - keep the backfill running without the manual map
            MANUAL_SECTOR_CLASSIFICATIONS = {}
        updates: list[tuple[str, str, str, str]] = []
        filled: list[str] = []
        linked: list[str] = []
        manual: list[str] = []
        for symbol in blanks:
            sector = str((yahoo.get(symbol) or {}).get("info", {}).get("sector") or "").strip()
            index = SECTOR_INDEXES.get(sector)
            if index:
                updates.append((sector, index, today, symbol))
                filled.append(symbol)
                continue
            manual_sector = MANUAL_SECTOR_CLASSIFICATIONS.get(symbol)
            if manual_sector:
                manual_index = SECTOR_INDEXES.get(manual_sector)
                if manual_index:
                    updates.append((manual_sector, manual_index, today, symbol))
                    filled.append(symbol)
                    manual.append(symbol)
                    continue
            base = re.sub(r"-RE\d*$", "", symbol)
            if base != symbol and base in parents:
                parent_sector, parent_index = parents[base]
                if parent_index:
                    updates.append((parent_sector, parent_index, today, symbol))
                    filled.append(symbol)
                    linked.append(symbol)
        if updates and not dry_run:
            connection.executemany(
                "UPDATE stock_classifications "
                "SET sector=?, sector_index=?, updated_at=? WHERE symbol=?",
                updates,
            )
            connection.commit()
        # Fill subsector from cached Yahoo industry data whenever it is missing.
        subsector_columns = {row[1] for row in connection.execute("PRAGMA table_info(stock_classifications)")}
        if "subsector" in subsector_columns:
            subsector_updates = []
            for symbol, payload, _fetched_at in connection.execute(
                """
                SELECT h.symbol, h.raw_payload_json, h.fetched_at
                FROM yahoo_fundamentals_history h
                WHERE h.fetched_at = (
                    SELECT MAX(fetched_at) FROM yahoo_fundamentals_history
                    WHERE symbol = h.symbol
                )
                """
            ):
                try:
                    industry = (json.loads(payload).get("info") or {}).get("industry")
                except (TypeError, ValueError):
                    industry = None
                if not industry:
                    continue
                current = connection.execute(
                    "SELECT subsector FROM stock_classifications WHERE symbol=?", (symbol,)
                ).fetchone()
                if current is not None and str(current[0] or "").strip():
                    continue
                subsector_updates.append((industry, today, symbol))
            if subsector_updates and not dry_run:
                connection.executemany(
                    "UPDATE stock_classifications SET subsector=?, updated_at=? WHERE symbol=?",
                    subsector_updates,
                )
                connection.commit()
        remaining = connection.execute(
            "SELECT COUNT(*) FROM stock_classifications "
            "WHERE sector IS NULL OR TRIM(COALESCE(sector, '')) = ''"
        ).fetchone()[0]
        return {
            "blank_before": len(blanks),
            "filled_from_yahoo": len(filled) - len(linked) - len(manual),
            "filled_from_manual": sorted(manual),
            "filled_from_parent": sorted(linked),
            "filled_symbols": sorted(filled),
            "blank_after": remaining,
            "dry_run": dry_run,
        }
    finally:
        connection.close()


def classify(market_cap_inr: float, large_floor: float, mid_floor: float) -> str:
    """Band a rupee market cap using the AMFI Large/Mid floors (in Rs crore)."""
    crore = market_cap_inr / 1e7
    if crore >= large_floor:
        return "Large Cap"
    if crore >= mid_floor:
        return "Mid Cap"
    return "Small Cap"


def backfill_market_cap_categories(
    *, fetch_missing: bool = False, dry_run: bool = False, assume_small_cap: bool = True
) -> dict:
    by_symbol, by_name, large_floor, mid_floor = _amfi_reference()
    today = datetime.now(timezone.utc).date().isoformat()
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        _ensure_source_column(connection)
        known = {row[0] for row in connection.execute("SELECT symbol FROM market_cap_categories")}
        universe = [
            row[0]
            for row in connection.execute(
                "SELECT DISTINCT symbol FROM stock_classifications ORDER BY symbol"
            )
        ]
        missing = [symbol for symbol in universe if symbol not in known]
        names = _company_names(connection)
        yahoo = _yahoo_info(connection)

        rows: list[tuple] = []
        from_name: list[str] = []
        for symbol in missing:
            match = by_name.get(normalize_company(names.get(symbol, "")))
            if match is None:
                long_name = yahoo.get(symbol, {}).get("info", {}).get("longName")
                match = by_name.get(normalize_company(long_name or ""))
            if match is None:
                continue
            rows.append((symbol, match["company"], match["category"],
                         match["average_market_cap"], AMFI_AS_OF, AMFI_SOURCE))
            from_name.append(symbol)

        still_missing = [symbol for symbol in missing if symbol not in set(from_name)]
        from_yahoo: list[str] = []
        unclassified: list[str] = []
        for symbol in still_missing:
            cached = yahoo.get(symbol) or {}
            market_cap = cached.get("info", {}).get("marketCap")
            if not isinstance(market_cap, (int, float)) or market_cap <= 0:
                unclassified.append(symbol)
                continue
            as_of = str(cached.get("fetched_at", ""))[:10] or today
            rows.append((symbol, names.get(symbol) or cached.get("info", {}).get("longName") or symbol,
                         classify(float(market_cap), large_floor, mid_floor),
                         float(market_cap) / 1e7, as_of, f"Yahoo marketCap {as_of}"))
            from_yahoo.append(symbol)

        live_filled: list[str] = []
        if fetch_missing and unclassified:
            live = _fetch_live_market_caps(unclassified)
            for symbol in list(unclassified):
                if symbol not in live:
                    continue
                rows.append((symbol, names.get(symbol) or symbol,
                             classify(live[symbol], large_floor, mid_floor),
                             live[symbol] / 1e7, today, f"Yahoo marketCap {today}"))
                live_filled.append(symbol)
                unclassified.remove(symbol)

        linked: list[str] = []
        parents = {
            row["symbol"]: (row["company"], row["category"], row["as_of"], row["source"])
            for row in connection.execute(
                "SELECT symbol, company, category, as_of, source FROM market_cap_categories"
            )
            if row["source"] != ASSUMED_SOURCE
        }
        for symbol, company, category, _cap, as_of, source in rows:
            parents.setdefault(symbol, (company, category, as_of, source))
        already_assumed = [
            row[0]
            for row in connection.execute(
                "SELECT symbol FROM market_cap_categories WHERE source=?", (ASSUMED_SOURCE,)
            )
        ]
        for symbol in dict.fromkeys([*unclassified, *already_assumed]):
            base = re.sub(r"-RE\d*$", "", symbol)
            if base == symbol or base not in parents:
                continue
            company, category, parent_as_of, parent_source = parents[base]
            rows.append((symbol, company, category, None, parent_as_of,
                         f"{parent_source} (parent symbol {base})"))
            linked.append(symbol)
            if symbol in unclassified:
                unclassified.remove(symbol)

        assumed: list[str] = []
        if assume_small_cap:
            for symbol in unclassified:
                rows.append((symbol, names.get(symbol) or symbol, "Small Cap", None, today,
                             ASSUMED_SOURCE))
                assumed.append(symbol)
            unclassified = []

        if rows and not dry_run:
            connection.executemany(
                """
                INSERT INTO market_cap_categories
                    (symbol, company, category, average_market_cap, as_of, source)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO NOTHING
                """,
                rows,
            )
            connection.executemany(
                "UPDATE market_cap_categories SET company=?, category=?, as_of=?, source=? "
                "WHERE symbol=? AND source=?",
                [(row[1], row[2], row[4], row[5], row[0], ASSUMED_SOURCE)
                 for row in rows if row[0] in set(linked)],
            )
            connection.commit()

        summary = {
            "missing_before": len(missing),
            "matched_by_company_name": len(from_name),
            "matched_by_yahoo_market_cap": len(from_yahoo),
            "matched_by_yahoo_live_scan": len(live_filled),
            "linked_to_parent_symbol": sorted(linked),
            "assumed_small_cap": sorted(assumed),
            "unresolved": sorted(unclassified),
            "large_floor_rs_cr": round(large_floor, 2),
            "mid_floor_rs_cr": round(mid_floor, 2),
            "dry_run": dry_run,
        }
        remaining = connection.execute(
            """
            SELECT COUNT(*) FROM value_provisional_rank_preview p
            LEFT JOIN market_cap_categories m ON m.symbol = p.symbol
            WHERE p.snapshot_date = (SELECT MAX(snapshot_date) FROM value_provisional_rank_preview)
              AND p.value_rank IS NOT NULL
              AND m.category IS NULL
            """
        ).fetchone()[0]
        summary["unclassified_in_latest_value_snapshot"] = remaining
    finally:
        connection.close()
    summary["sectors"] = backfill_sector_classifications(dry_run=dry_run)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch-missing", action="store_true",
                        help="Scan Yahoo for symbols with no cached market cap.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Report what would be filled without writing.")
    parser.add_argument("--sectors", action="store_true",
                        help="Run only the blank-sector fill.")
    parser.add_argument("--no-assume-small", action="store_true",
                        help="Leave symbols without an AMFI row or Yahoo market cap unbanded.")
    args = parser.parse_args()
    if args.sectors:
        print(json.dumps(backfill_sector_classifications(dry_run=args.dry_run), indent=2))
        return
    print(json.dumps(
        backfill_market_cap_categories(
            fetch_missing=args.fetch_missing,
            dry_run=args.dry_run,
            assume_small_cap=not args.no_assume_small,
        ),
        indent=2,
    ))


if __name__ == "__main__":
    main()
