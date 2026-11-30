"""Collect latest public NSE iXBRL renderings into review-only SQLite staging.

The NSE page loads filing metadata from its public JSON feed, then links to a
human-readable iXBRL HTML page. This collector keeps those parsed rows and
derived values in a separate REVIEW table; it never promotes values into the
accepted financials, snapshots, ranks, or Momentum tables.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from .filing_discovery import HEADERS, NSE_EQUITY_MASTER, NSE_FILING_PAGE, fetch_active_nse_symbols
from .filing_store import utc_now


ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "nse_stock_prices.sqlite3"
NSE_BASE = "https://www.nseindia.in"
INTEGRATED_API = NSE_BASE + "/api/integrated-filing-results"
PAGE_SIZE = 2000
PARSER_VERSION = "rendered-rows-v4"
ALIASES = {
    "operating_cash_flow": {
        "netcashflowsfromusedinoperatingactivities",
        "netcashflowfromoperatingactivities",
        "netcashgeneratedfromoperatingactivities",
    },
    "capex_ppe": {"purchaseofpropertyplantandequipment"},
    "ppe_disposal_proceeds": {"proceedsfromsalesofpropertyplantequipment",
                               "proceedsfromsalesofpropertyplantandequipment",
                               "proceedsfromsaleofpropertyplantequipment",
                               "proceedsfromsaleoffixedassets"},
    "debt_current": {"borrowingscurrent"},
    "debt_noncurrent": {"borrowingsnoncurrent"},
    "debt_direct": {"borrowingsotherthandebtsecurities"},
    "total_equity": {"totalequity"},
    "cash": {"cashandcashequivalents"},
    "other_bank_balances": {"bankbalanceotherthancashandcashequivalents",
                             "bankbalanceotherthanaabove"},
    "lease_liabilities": {"leaseliabilities", "leaseliability"},
    "lease_liability_payments": {"paymentsofleaseliabilities"},
    "paid_up_share_capital": {"paidupequitysharecapital"},
    "face_value": {"facevalueofequitysharecapital"},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS value_stock_universe (
    symbol TEXT PRIMARY KEY, isin TEXT, company TEXT, sector TEXT,
    active INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS value_rendered_filing_imports (
    filing_key TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    isin TEXT,
    company_name TEXT,
    filing_type TEXT NOT NULL,
    period_end TEXT,
    filing_date TEXT,
    consolidation TEXT,
    source_url TEXT NOT NULL,
    source_sha256 TEXT,
    source_currency TEXT,
    source_scale TEXT,
    parsed_row_count INTEGER NOT NULL DEFAULT 0,
    rows_json TEXT NOT NULL DEFAULT '[]',
    candidates_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'DISCOVERED',
    parser_version TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_rendered_import_symbol_date
    ON value_rendered_filing_imports(symbol, period_end DESC, filing_date DESC);
"""


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)


def _canonical(value: str) -> str:
    return "".join(ch.lower() for ch in value if ch.isalnum())


def _decimal(value: str) -> Decimal | None:
    raw = value.strip().replace(",", "")
    if not raw or raw.lower() in {"-", "—", "null", "na", "n/a"}:
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("() ")
    try:
        parsed = Decimal(raw)
    except InvalidOperation:
        return None
    return -parsed if negative else parsed


def _candidate_rows_from_extracted(extracted: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    candidates: dict[str, list[dict[str, Any]]] = {name: [] for name in ALIASES}
    for row in extracted:
        canonical_label = _canonical(row["label"])
        for field, labels in ALIASES.items():
            matches_label = canonical_label in labels
            if field == "total_equity" and re.fullmatch(r"totalequity[a-z]", canonical_label):
                matches_label = True
            if matches_label:
                values = [value for value in row["numeric_values"] if value is not None]
                candidates[field].append({
                    "label": row["label"], "section": row["section"],
                    "raw_values": row["raw_values"], "numeric_values": values,
                })
    return candidates


def _filing_row_metadata(extracted: list[dict[str, Any]]) -> dict[str, Any]:
    def row_value(predicate, section_term: str | None = None) -> str | None:
        for row in extracted:
            label = _canonical(row["label"])
            section = row["section"].casefold()
            if predicate(label) and (section_term is None or section_term in section):
                values = row.get("raw_values") or []
                if values:
                    return values[-1].strip()
        return None

    ytd_audit = row_value(lambda label: "auditedorunaudited" in label and "yeartodate" in label)
    quarter_audit = row_value(lambda label: "auditedorunaudited" in label and "quarterended" in label)
    flow_start = row_value(lambda label: label == "dateofstartofreportingperiod", "cash flow")
    reporting_quarter = row_value(lambda label: label == "reportingquarter")
    return {
        "audit_status_ytd": ytd_audit,
        "audit_status_quarter": quarter_audit,
        "reporting_quarter": reporting_quarter,
        "flow_period_start": _date_key(flow_start) if flow_start else None,
    }


def _parsed_rows_and_metadata(html: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    extracted: list[dict[str, Any]] = []
    active_section = ""
    for node in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "table"]):
        if node.name != "table":
            heading = " ".join(node.get_text(" ", strip=True).split())
            if not _canonical(heading).startswith("amountin"):
                active_section = heading
            continue
        for tr in node.find_all("tr"):
            cells = tr.find_all(["th", "td"], recursive=False)
            if len(cells) < 2:
                continue
            texts = [" ".join(cell.get_text(" ", strip=True).split()) for cell in cells]
            label_index = next((i for i, text in enumerate(texts)
                                if text and not re.fullmatch(r"\(?[A-Za-z0-9]+\)?", text)), None)
            if label_index is None:
                continue
            label = texts[label_index]
            value_texts = texts[label_index + 1:]
            if not any(value_texts):
                continue
            extracted.append({
                "section": active_section, "label": label,
                "raw_values": value_texts,
                "numeric_values": [str(number) if (number := _decimal(value)) is not None else None
                                   for value in value_texts],
            })
    all_text = " ".join(soup.stripped_strings)
    currency = "INR" if re.search(r"\bINR\b|Indian Rupee|Rupees", all_text, re.I) else None
    scale = None
    scale_match = re.search(r"Amount\s+in\s*\(([^)]+)\)", all_text, re.I)
    if scale_match:
        scale = _canonical(scale_match.group(1)).upper()

    metadata = {
        "currency": currency,
        "scale": scale,
        "statement_basis": (
            "consolidated" if re.search(r"Nature of report standalone or consolidated\s+Consolidated", all_text, re.I)
            else "standalone" if re.search(r"Nature of report standalone or consolidated\s+Standalone", all_text, re.I)
            else None
        ),
        **_filing_row_metadata(extracted),
    }
    return extracted, {"metadata": metadata, "candidate_rows": _candidate_rows_from_extracted(extracted)}


def parse_rendered_filing(html: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse all visible table rows while preserving source labels and values."""
    return _parsed_rows_and_metadata(html)


def _date_key(value: str | None) -> str:
    if not value:
        return ""
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%m-%Y %H:%M:%S",
                "%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return value


def fetch_filing_metadata(session: requests.Session, *, timeout: float = 40,
                          page_size: int = PAGE_SIZE) -> list[dict[str, Any]]:
    """Read the filing list exposed by NSE's Integrated Filing page in pages."""
    session.headers.update(HEADERS)
    session.get(NSE_FILING_PAGE, timeout=timeout).raise_for_status()
    records: list[dict[str, Any]] = []
    page = 1
    while True:
        response = session.get(
            INTEGRATED_API,
            params={"index": "equities", "period_ended": "all",
                    "type": "Integrated Filing- Financials", "page": page,
                    "size": page_size},
            headers={"Referer": NSE_FILING_PAGE, "Accept": "application/json, text/plain, */*"},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
        batch = payload.get("data") or []
        if not batch:
            break
        records.extend(batch)
        if len(batch) < page_size:
            break
        page += 1
        time.sleep(0.2)
    return records


def select_latest_filings(records: list[dict[str, Any]], active_symbols: set[str]) -> dict[str, dict[str, Any]]:
    """Prefer the latest consolidated report per active symbol; fall back to standalone."""
    by_basis: dict[str, dict[str, dict[str, Any]]] = {"consolidated": {}, "standalone": {}}
    for record in records:
        symbol = str(record.get("symbol") or "").strip().upper()
        if symbol not in active_symbols or not record.get("ixbrl"):
            continue
        basis = str(record.get("consolidated") or "").strip().lower()
        if basis not in {"consolidated", "standalone"}:
            continue
        old = by_basis[basis].get(symbol)
        rank = (_date_key(record.get("qe_Date")), _date_key(record.get("broadcast_Date")))
        if old and rank < (_date_key(old.get("qe_Date")), _date_key(old.get("broadcast_Date"))):
            continue
        by_basis[basis][symbol] = record
    return {symbol: (by_basis["consolidated"].get(symbol) or by_basis["standalone"].get(symbol))
            for symbol in active_symbols
            if by_basis["consolidated"].get(symbol) or by_basis["standalone"].get(symbol)}


def _filing_key(symbol: str, url: str) -> str:
    return hashlib.sha256(f"{symbol.upper()}|{url}".encode()).hexdigest()


def _candidate_metrics(parsed: dict[str, Any], price_row: tuple[Any, Any] | None) -> dict[str, Any]:
    rows = parsed["candidate_rows"]
    values: dict[str, Decimal | None] = {}
    for field, matches in rows.items():
        # Use the statement section appropriate to each item when a rendering
        # repeats a label in both financial results and supporting statements.
        if field in {"operating_cash_flow", "capex_ppe", "ppe_disposal_proceeds",
                     "lease_liability_payments"}:
            preferred = [row for row in matches if "cash flow" in row.get("section", "").lower()]
        elif field in {"debt_current", "debt_noncurrent", "debt_direct", "total_equity", "cash",
                       "other_bank_balances", "lease_liabilities"}:
            preferred = [row for row in matches if any(term in row.get("section", "").lower()
                                                       for term in ("asset and liabilit", "balance sheet"))]
        else:
            preferred = [row for row in matches if "financial results" in row.get("section", "").lower()]
        chosen = preferred if preferred else matches
        if len(chosen) == 1 and chosen[0]["numeric_values"]:
            numerics = [Decimal(value) for value in chosen[0]["numeric_values"]]
            values[field] = numerics[-1] if all(value == numerics[-1] for value in numerics) else None
        elif chosen:
            # Repeated identical facts remain usable; conflicting values do not.
            flattened = [Decimal(value) for row in chosen for value in row["numeric_values"]]
            values[field] = flattened[-1] if flattened and all(value == flattened[-1] for value in flattened) else None
        else:
            values[field] = None
    debt = (values.get("debt_current") + values.get("debt_noncurrent")
            if values.get("debt_current") is not None and values.get("debt_noncurrent") is not None
            else values.get("debt_direct"))
    equity = values.get("total_equity")
    cash = values.get("cash")
    ocf = values.get("operating_cash_flow")
    capex = values.get("capex_ppe")
    ppe_disposals = values.get("ppe_disposal_proceeds")
    fcf = ocf - capex if ocf is not None and capex is not None else None
    fcf_after_disposals = (ocf - capex + ppe_disposals
                           if ocf is not None and capex is not None and ppe_disposals is not None else None)
    debt_equity = debt / equity if debt is not None and equity else None
    shares = None
    if values.get("paid_up_share_capital") is not None and values.get("face_value"):
        shares = values["paid_up_share_capital"] * Decimal("100000") / values["face_value"]
    price_date, price = price_row if price_row else (None, None)
    price_decimal = Decimal(str(price)) if price is not None else None
    market_cap_crore = (price_decimal * shares / Decimal("10000000")
                        if price_decimal is not None and shares is not None else None)
    scale = parsed["metadata"].get("scale")
    # Only ₹ lakh values have a supported conversion here. Other scales remain raw review data.
    if scale == "LAKHS":
        debt_crore = debt / 100 if debt is not None else None
        cash_crore = cash / 100 if cash is not None else None
        ocf_crore = ocf / 100 if ocf is not None else None
        fcf_crore = fcf / 100 if fcf is not None else None
    else:
        debt_crore = cash_crore = ocf_crore = fcf_crore = None
    ev = market_cap_crore + debt_crore - cash_crore if (
        market_cap_crore is not None and debt_crore is not None and cash_crore is not None
    ) else None
    fcf_yield_pct = fcf_crore / market_cap_crore * 100 if fcf_crore is not None and market_cap_crore else None
    ocf_ev_yield_pct = ocf_crore / ev * 100 if ocf_crore is not None and ev else None
    return {
        "status": "REVIEW",
        "raw_inputs": {key: str(value) if value is not None else None for key, value in values.items()},
        "filing_metadata": parsed.get("metadata", {}),
        "total_debt": str(debt) if debt is not None else None,
        "fcf": str(fcf) if fcf is not None else None,
        "fcf_after_ppe_disposals": str(fcf_after_disposals) if fcf_after_disposals is not None else None,
        "debt_equity": str(debt_equity) if debt_equity is not None else None,
        "shares_approx": str(shares) if shares is not None else None,
        "price_date": price_date,
        "price": str(price_decimal) if price_decimal is not None else None,
        "market_cap_crore_approx": str(market_cap_crore) if market_cap_crore is not None else None,
        "enterprise_value_crore_approx": str(ev) if ev is not None else None,
        "six_month_fcf_crore": str(fcf_crore) if fcf_crore is not None else None,
        "six_month_ocf_crore": str(ocf_crore) if ocf_crore is not None else None,
        "six_month_fcf_yield_pct": str(fcf_yield_pct) if fcf_yield_pct is not None else None,
        "six_month_ocf_ev_yield_pct": str(ocf_ev_yield_pct) if ocf_ev_yield_pct is not None else None,
        "yield_note": "Six-month values only; TTM periods and exact share-count verification are required for annual valuation metrics.",
    }


def reparse_staged_candidates(database: Path = DATABASE) -> int:
    """Rebuild candidate mappings from already stored rendered rows, offline."""
    with sqlite3.connect(database, timeout=60) as db:
        ensure_schema(db)
        records = db.execute("""
            SELECT filing_key,rows_json,source_currency,source_scale,consolidation
            FROM value_rendered_filing_imports WHERE status='PARSED'
        """).fetchall()
        for key, rows_text, currency, scale, basis in records:
            extracted = json.loads(rows_text or "[]")
            metadata = {"currency": currency, "scale": scale, "statement_basis": basis,
                        **_filing_row_metadata(extracted)}
            parsed = {"metadata": metadata,
                      "candidate_rows": _candidate_rows_from_extracted(extracted)}
            candidates = _candidate_metrics(parsed, None)
            db.execute("""UPDATE value_rendered_filing_imports
                SET candidates_json=?,parser_version=? WHERE filing_key=?""",
                (json.dumps(candidates, separators=(",", ":")), PARSER_VERSION, key))
        db.commit()
    return len(records)


def _get(session: requests.Session, url: str, *, timeout: float = 40, attempts: int = 4) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = session.get(url, timeout=timeout, headers={"Referer": NSE_FILING_PAGE})
            if response.status_code == 429 or response.status_code >= 500:
                retry_after = response.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else 2 ** attempt
                time.sleep(min(wait, 60))
                continue
            response.raise_for_status()
            return response
        except requests.RequestException as error:
            last_error = error
            if attempt + 1 < attempts:
                time.sleep(2 ** attempt)
    if last_error:
        raise last_error
    raise requests.RequestException(f"NSE request failed: {url}")


def _symbols_with_missing_inputs(db: sqlite3.Connection) -> set[str]:
    """Symbols needing an NSE retry because key candidates are absent."""
    targeted = {row[0] for row in db.execute("""
        SELECT u.symbol FROM value_stock_universe u
        WHERE u.active=1 AND NOT EXISTS (
          SELECT 1 FROM value_rendered_filing_imports f
          WHERE f.symbol=u.symbol AND f.status='PARSED'
        )
    """)}
    rows = db.execute("""
        SELECT f.symbol,f.source_scale,f.candidates_json
        FROM value_rendered_filing_imports f
        JOIN (SELECT symbol,MAX(period_end) d FROM value_rendered_filing_imports
              WHERE status='PARSED' GROUP BY symbol) x
          ON x.symbol=f.symbol AND x.d=f.period_end
        WHERE f.status='PARSED'
    """).fetchall()
    for symbol, scale, text in rows:
        raw = json.loads(text or "{}").get("raw_inputs", {})
        debt_missing = (raw.get("debt_current") is None
                        and raw.get("debt_noncurrent") is None
                        and raw.get("debt_direct") is None)
        if (scale not in {"LAKHS", "CRORE", "CRORES", "THOUSANDINR", "INR"}
                or any(raw.get(key) is None for key in (
                    "operating_cash_flow", "capex_ppe", "total_equity", "cash",
                    "paid_up_share_capital", "face_value")) or debt_missing):
            targeted.add(symbol)
    return targeted


def import_all(*, database: Path = DATABASE, limit: int | None = None,
               delay: float = 0.25, force: bool = False,
               progress_every: int = 25,
               only_symbols: set[str] | None = None) -> dict[str, int]:
    """Refresh the official universe and stage each symbol's latest filing."""
    session = requests.Session()
    symbols = fetch_active_nse_symbols(session)
    if only_symbols is not None:
        symbols = [item for item in symbols if item["symbol"] in only_symbols]
    if limit is not None:
        symbols = symbols[:max(0, limit)]
    symbol_map = {item["symbol"]: item for item in symbols}
    records = fetch_filing_metadata(session)
    latest = select_latest_filings(records, set(symbol_map))
    with sqlite3.connect(database, timeout=60) as db:
        ensure_schema(db)
        now = utc_now()
        if limit is None and only_symbols is None:
            db.execute("UPDATE value_stock_universe SET active=0")
        for item in symbols:
            db.execute("""
                INSERT INTO value_stock_universe(symbol,isin,company,active,updated_at)
                VALUES(?,?,?,1,?) ON CONFLICT(symbol) DO UPDATE SET
                    isin=excluded.isin,company=excluded.company,active=1,updated_at=excluded.updated_at
            """, (item["symbol"], item.get("isin"), item.get("company_name"), now))
        db.commit()

        inserted = skipped = failed = no_filing = 0
        prices = {row[0]: (row[1], row[2]) for row in db.execute("""
            SELECT p.symbol,p.trade_date,p.close FROM daily_prices p
            JOIN (SELECT symbol,MAX(trade_date) AS d FROM daily_prices WHERE close IS NOT NULL GROUP BY symbol) x
              ON x.symbol=p.symbol AND x.d=p.trade_date WHERE p.close IS NOT NULL
        """)}
        for index, symbol in enumerate(symbol_map, start=1):
            item = symbol_map[symbol]
            record = latest.get(symbol)
            if not record:
                no_filing += 1
                continue
            url = str(record["ixbrl"])
            key = _filing_key(symbol, url)
            old = db.execute("SELECT status,parser_version FROM value_rendered_filing_imports WHERE filing_key=?", (key,)).fetchone()
            if old and old[0] == "PARSED" and old[1] == PARSER_VERSION and not force:
                skipped += 1
                continue
            try:
                response = _get(session, url)
                rows, parsed = parse_rendered_filing(response.text)
                if len(rows) < 10:
                    raise ValueError(f"Rendered report yielded only {len(rows)} table rows")
                price_row = prices.get(symbol)
                candidates = _candidate_metrics(parsed, price_row)
                digest = hashlib.sha256(response.content).hexdigest()
                filing_date = _date_key(record.get("broadcast_Date"))
                period_end = _date_key(record.get("qe_Date"))
                db.execute("""
                    INSERT INTO value_rendered_filing_imports(
                        filing_key,symbol,isin,company_name,filing_type,period_end,filing_date,
                        consolidation,source_url,source_sha256,source_currency,source_scale,
                        parsed_row_count,rows_json,candidates_json,status,parser_version,fetched_at,error_message
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PARSED',?,?,NULL)
                    ON CONFLICT(filing_key) DO UPDATE SET
                        isin=excluded.isin,company_name=excluded.company_name,period_end=excluded.period_end,
                        filing_date=excluded.filing_date,consolidation=excluded.consolidation,
                        source_sha256=excluded.source_sha256,source_currency=excluded.source_currency,
                        source_scale=excluded.source_scale,parsed_row_count=excluded.parsed_row_count,
                        rows_json=excluded.rows_json,candidates_json=excluded.candidates_json,
                        status='PARSED',parser_version=excluded.parser_version,fetched_at=excluded.fetched_at,
                        error_message=NULL
                """, (
                    key, symbol, item.get("isin"), item.get("company_name") or record.get("cmName"),
                    record.get("type") or "Integrated Filing- Financials", period_end, filing_date,
                    record.get("consolidated"), url, digest, parsed["metadata"].get("currency"),
                    parsed["metadata"].get("scale"), len(rows),
                    json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(candidates, ensure_ascii=False, separators=(",", ":")),
                    PARSER_VERSION, utc_now(),
                ))
                inserted += 1
            except Exception as error:
                db.execute("""
                    INSERT INTO value_rendered_filing_imports(
                        filing_key,symbol,isin,company_name,filing_type,period_end,filing_date,
                        consolidation,source_url,status,parser_version,fetched_at,error_message
                    ) VALUES(?,?,?,?,?,?,?,?,?,'FETCH_FAILED',?,?,?)
                    ON CONFLICT(filing_key) DO UPDATE SET
                        status=CASE WHEN value_rendered_filing_imports.status='PARSED'
                                    THEN 'PARSED' ELSE 'FETCH_FAILED' END,
                        fetched_at=excluded.fetched_at,error_message=excluded.error_message
                """, (key, symbol, item.get("isin"), item.get("company_name") or record.get("cmName"),
                      record.get("type") or "Integrated Filing- Financials", _date_key(record.get("qe_Date")),
                      _date_key(record.get("broadcast_Date")), record.get("consolidated"), url,
                      PARSER_VERSION, utc_now(), f"{type(error).__name__}: {error}"[:1000]))
                failed += 1
            if index % max(1, progress_every) == 0:
                db.commit()
                print(f"Progress {index}/{len(symbol_map)}: parsed={inserted}, skipped={skipped}, failed={failed}, no filing={no_filing}", flush=True)
            if delay:
                time.sleep(delay)
        db.commit()
    return {"universe": len(symbol_map), "filings_available": len(latest), "parsed": inserted,
            "skipped": skipped, "failed": failed, "no_filing": no_filing}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--limit", type=int, help="Process only the first N official equity symbols")
    parser.add_argument("--delay", type=float, default=0.5, help="Pause between report fetches; default 0.5 s")
    parser.add_argument("--force", action="store_true", help="Re-fetch already parsed latest filings")
    parser.add_argument("--retry-missing-inputs", action="store_true",
                        help="Re-fetch only active symbols missing required parsed NSE input candidates")
    parser.add_argument("--reparse-staged", action="store_true",
                        help="Rebuild candidate mappings from saved parsed rows without network access")
    parser.add_argument("--progress-every", type=int, default=25)
    args = parser.parse_args()
    if args.reparse_staged:
        count = reparse_staged_candidates(args.database)
        print(f"Reparsed {count} staged filings from stored rows; no NSE downloads or score writes.")
        return
    target = None
    if args.retry_missing_inputs:
        with sqlite3.connect(args.database) as db:
            ensure_schema(db)
            target = _symbols_with_missing_inputs(db)
        print(f"Retrying latest NSE filing for {len(target)} symbols with missing/unparsed candidates.",
              flush=True)
    summary = import_all(database=args.database, limit=args.limit, delay=args.delay,
                         force=(args.force or args.retry_missing_inputs),
                         progress_every=args.progress_every, only_symbols=target)
    print("NSE rendered filing import:", json.dumps(summary, ensure_ascii=False))
    print("All parsed values are in REVIEW staging; no accepted financials, ranks, or Momentum rows were changed.")


if __name__ == "__main__":
    main()
