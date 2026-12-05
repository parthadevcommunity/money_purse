"""Discover filings from NSE's public Integrated Filing pages, without private APIs."""

from __future__ import annotations

import csv
import io
import sqlite3
import time
from datetime import datetime
from urllib.parse import urlencode, urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from .filing_store import ensure_schema, save_discoveries


NSE_EQUITY_MASTER = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_FILING_PAGE = "https://www.nseindia.com/companies-listing/corporate-integrated-filing"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; MoneyPurseValueFilingCollector/1.0)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
INDIA_TZ = ZoneInfo("Asia/Kolkata")


class FilingDiscoveryUnavailable(RuntimeError):
    """Raised when NSE's official public page does not expose a parseable listing."""


def _clean(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _header_key(value: str) -> str:
    return "".join(ch for ch in _clean(value).lower() if ch.isalnum())


HEADER_ALIASES = {
    "symbol": {"symbol", "tradingsymbol"},
    "company_name": {"companyname", "company", "companynameofissuer"},
    "reporting_period": {"quarterenddate", "periodended", "quarterended"},
    "filing_type": {"typeofsubmission", "period", "filingtype"},
    "consolidation": {"consolidatedstandalone", "consolidatednonconsolidated", "consolidated"},
    "filing_date": {"broadcastdatetime", "broadcastdate", "filingdate"},
    "revision_date": {"reviseddatetime", "reviseddate"},
    "revision_remarks": {"revisionremarks", "remarks"},
    "xbrl": {"xbrl", "xbrllink", "xbrlfilelink"},
}


def _date_iso(value: str) -> str | None:
    value = _clean(value)
    if not value:
        return None
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%d-%m-%Y %H:%M:%S",
                "%d-%m-%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_filing_page(html: str, page_url: str = NSE_FILING_PAGE) -> list[dict[str, str | None]]:
    """Parse only rows and XBRL links actually present in NSE's public HTML."""
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, str | None]] = []
    for table in soup.find_all("table"):
        header_row = table.find("tr")
        if not header_row:
            continue
        headers = [_header_key(cell.get_text(" ", strip=True)) for cell in header_row.find_all(["th", "td"])]
        columns: dict[str, int] = {}
        for standard, aliases in HEADER_ALIASES.items():
            match = next((i for i, header in enumerate(headers) if header in aliases), None)
            if match is not None:
                columns[standard] = match
        if "xbrl" not in columns or not ("symbol" in columns or "company_name" in columns):
            continue
        for row in table.find_all("tr")[1:]:
            cells = row.find_all(["td", "th"])
            if not cells:
                continue
            values = [_clean(cell.get_text(" ", strip=True)) for cell in cells]
            if len(values) <= columns["xbrl"]:
                continue
            xbrl_cell = cells[columns["xbrl"]]
            anchor = xbrl_cell.find("a", href=True)
            if not anchor:
                continue
            xbrl_url = urljoin(page_url, anchor["href"].strip())
            symbol = values[columns["symbol"]].upper() if "symbol" in columns and len(values) > columns["symbol"] else ""
            company = values[columns["company_name"]] if "company_name" in columns and len(values) > columns["company_name"] else ""
            period_label = values[columns["reporting_period"]] if "reporting_period" in columns and len(values) > columns["reporting_period"] else ""
            filing_label = values[columns["filing_date"]] if "filing_date" in columns and len(values) > columns["filing_date"] else ""
            revision_label = values[columns["revision_date"]] if "revision_date" in columns and len(values) > columns["revision_date"] else ""
            remarks = values[columns["revision_remarks"]] if "revision_remarks" in columns and len(values) > columns["revision_remarks"] else ""
            results.append({
                "symbol": symbol,
                "company_name": company,
                "filing_type": values[columns["filing_type"]] if "filing_type" in columns and len(values) > columns["filing_type"] else "Integrated Filing - Financials",
                "reporting_period": period_label,
                "filing_date": _date_iso(filing_label),
                "source_url": page_url,
                "xbrl_url": xbrl_url,
                "revision_date": _date_iso(revision_label),
                "revision_remarks": remarks or None,
                "consolidation": values[columns["consolidation"]] if "consolidation" in columns and len(values) > columns["consolidation"] else None,
            })
    # Preserve revisions while removing exact duplicate rows returned by the page.
    unique: dict[tuple[str, str, str], dict[str, str | None]] = {}
    for filing in results:
        key = (str(filing.get("symbol")), str(filing.get("reporting_period")), str(filing.get("xbrl_url")))
        unique[key] = filing
    return list(unique.values())


def fetch_active_nse_symbols(session: requests.Session | None = None, timeout: float = 30) -> list[dict[str, str]]:
    client = session or requests.Session()
    response = client.get(NSE_EQUITY_MASTER, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
    result = []
    for row in reader:
        normalized = {_header_key(key): _clean(value or "") for key, value in row.items() if key}
        symbol = normalized.get("symbol", "").upper()
        if not symbol:
            continue
        result.append({
            "symbol": symbol,
            "company_name": normalized.get("nameofcompany", ""),
            "isin": normalized.get("isinnumber", ""),
        })
    if not result:
        raise FilingDiscoveryUnavailable("NSE equity master returned no symbols or changed its columns")
    return result


def sync_universe(db: sqlite3.Connection, symbols: list[dict[str, str]]) -> int:
    ensure_schema(db)
    now = datetime.now(INDIA_TZ).isoformat(timespec="seconds")
    for item in symbols:
        db.execute("""
            INSERT INTO value_stock_universe(symbol,isin,company,active,updated_at)
            VALUES(?,?,?,1,?)
            ON CONFLICT(symbol) DO UPDATE SET
                isin=COALESCE(excluded.isin,value_stock_universe.isin),
                company=COALESCE(excluded.company,value_stock_universe.company),
                active=1,updated_at=excluded.updated_at
        """, (item["symbol"], item.get("isin") or None, item.get("company_name") or None, now))
    # Universe refreshes should retain the local sector classification used by
    # Value peer scoring, even though the NSE equity master has no sector field.
    db.execute("""
        UPDATE value_stock_universe
        SET sector=(SELECT sc.sector FROM stock_classifications sc
                    WHERE sc.symbol=value_stock_universe.symbol)
        WHERE (sector IS NULL OR TRIM(sector)='')
          AND EXISTS (SELECT 1 FROM stock_classifications sc
                      WHERE sc.symbol=value_stock_universe.symbol
                        AND sc.sector IS NOT NULL AND TRIM(sc.sector)<>'')
    """)
    current_symbols = {item["symbol"] for item in symbols}
    if current_symbols:
        placeholders = ",".join("?" for _ in current_symbols)
        db.execute(f"UPDATE value_stock_universe SET active=0 WHERE symbol NOT IN ({placeholders})", tuple(sorted(current_symbols)))
    db.commit()
    return len(symbols)


def public_page_url(symbol: str | None = None) -> str:
    params = {"integratedType": "Integrated Filing- Financials", "tabIndex": "equity"}
    if symbol:
        params["symbol"] = symbol.upper()
    return f"{NSE_FILING_PAGE}?{urlencode(params)}"


def discover_from_public_page(symbol: str | None = None, *, timeout: float = 30,
                              session: requests.Session | None = None) -> list[dict[str, str | None]]:
    """Fetch NSE's documented filing page; fail closed if it is client-rendered/empty."""
    client = session or requests.Session()
    client.headers.update(HEADERS)
    url = public_page_url(symbol)
    response = client.get(url, timeout=timeout)
    response.raise_for_status()
    filings = parse_filing_page(response.text, url)
    if not filings:
        raise FilingDiscoveryUnavailable(
            "NSE's public page returned no server-rendered filing rows. "
            "Automated discovery is paused rather than calling an undocumented internal endpoint."
        )
    if symbol:
        filings = [filing for filing in filings if filing.get("symbol") == symbol.upper()]
    return filings


def discover_and_store(db: sqlite3.Connection, symbols: list[str] | None = None, *,
                       delay_seconds: float = 1.0, timeout: float = 30,
                       session: requests.Session | None = None) -> dict[str, int]:
    ensure_schema(db)
    targets = symbols if symbols else [None]
    client = session or requests.Session()
    inserted = duplicates = amendments = failures = 0
    errors = []
    universe = {row[0]: (row[1], row[2]) for row in db.execute(
        "SELECT symbol,isin,company FROM value_stock_universe"
    )}
    for index, symbol in enumerate(targets):
        try:
            filings = discover_from_public_page(symbol, timeout=timeout, session=client)
            for filing in filings:
                known = universe.get(str(filing.get("symbol") or "").upper(), (None, None))
                filing["isin"] = known[0]
                filing["company_name"] = filing.get("company_name") or known[1]
            new_count, duplicate_count, amended_count = save_discoveries(db, filings)
            inserted += new_count
            duplicates += duplicate_count
            amendments += amended_count
        except (requests.RequestException, FilingDiscoveryUnavailable) as error:
            failures += 1
            errors.append(f"{symbol or 'all'}: {type(error).__name__}: {error}")
        if delay_seconds and index + 1 < len(targets):
            time.sleep(delay_seconds)
    db.commit()
    return {"inserted": inserted, "duplicates": duplicates, "amendments": amendments,
            "failures": failures, "errors": errors}


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    from market_analytics import PROJECT_ROOT
    parser.add_argument("--database", type=Path, default=PROJECT_ROOT / "nse_stock_prices.sqlite3")
    parser.add_argument("--symbol", action="append", help="Pilot symbols; repeat to add more")
    parser.add_argument("--refresh-universe", action="store_true", help="Refresh the official NSE equity master")
    parser.add_argument("--pilot-limit", type=int, default=20)
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=30) as db:
        ensure_schema(db)
        targets = args.symbol
        if args.refresh_universe:
            universe = fetch_active_nse_symbols()
            sync_universe(db, universe)
            targets = targets or [item["symbol"] for item in universe[:max(1, args.pilot_limit)]]
        result = discover_and_store(db, targets)
        print(f"Filings inserted: {result['inserted']}; duplicates: {result['duplicates']}; amendments: {result['amendments']}; discovery failures: {result['failures']}")
        for error in result["errors"]:
            print(error)
