"""Discover BSE financial result filings for stocks missing NSE earnings growth.

BSE result announcements link to company-filed PDFs rather than a stable,
documented historical fundamentals API. This module discovers those filings;
it only calculates/stages growth when annual PAT facts are explicitly supplied
with comparable period, basis, unit, and source metadata.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests

from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
API = "https://api.bseindia.com/BseIndiaAPI/api"
ANNOUNCEMENTS = f"{API}/AnnSubCategoryGetData/w"
SECURITIES = f"{API}/ListofScripData/w"
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.bseindia.com",
    "Referer": "https://www.bseindia.com/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.5",
    "Connection": "keep-alive",
    "Sec-Fetch-Site": "same-site",
}


def _log(message: str) -> None:
    print(f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}", flush=True)


def _request_json(session: requests.Session, url: str, params: dict[str, Any]) -> Any:
    response = session.get(url, params=params, headers=HEADERS, timeout=30)
    response.raise_for_status()
    return response.json()


def missing_growth_symbols(db: sqlite3.Connection) -> list[dict[str, str]]:
    """Return active inventory names whose NSE-derived annual growth is absent."""
    rows = db.execute("""SELECT u.symbol,u.isin,u.company
        FROM value_stock_universe u JOIN value_metric_input_inventory i USING(symbol)
        WHERE u.active=1
        ORDER BY u.symbol""").fetchall()
    missing: list[dict[str, str]] = []
    for symbol, isin, company in rows:
        payload = json.loads(db.execute(
            "SELECT inputs_json FROM value_metric_input_inventory WHERE symbol=?", (symbol,)
        ).fetchone()[0] or "{}")
        sources = json.loads(db.execute(
            "SELECT normalized_financials_json FROM value_metric_input_inventory WHERE symbol=?", (symbol,)
        ).fetchone()[0] or "{}")
        # The final effective value can be an Upstox fallback. We specifically
        # target stocks without an NSE-derived growth value, regardless of fallback.
        nse_growth = (sources.get("nse_ratio_candidates", {}).get("earnings_growth", {})
                      .get("value"))
        if nse_growth is None:
            missing.append({"symbol": symbol, "isin": isin or "", "company": company or ""})
    return missing


def _security_map(session: requests.Session, isins: set[str]) -> dict[str, dict[str, str]]:
    data = _request_json(session, SECURITIES, {
        "scripcode": "", "Group": "", "industry": "", "segment": "Equity", "status": "Active",
    })
    records = data if isinstance(data, list) else data.get("Table", data.get("Table1", []))
    mapped: dict[str, dict[str, str]] = {}
    for row in records:
        isin = str(row.get("ISIN_NUMBER", row.get("ISIN", row.get("ISINNO", "")))).strip().upper()
        if isin in isins:
            mapped[isin] = {
                "scrip_code": str(row.get("SCRIP_CD", row.get("SCRIPCODE", row.get("SCRIP_CODE", "")))).strip(),
                "security_name": str(row.get("Scrip_Name", row.get("SCRIP_NAME", row.get("Security_Name", "")))).strip(),
            }
    return mapped


def _result_rows(session: requests.Session, scrip_code: str, start: date, end: date) -> list[dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    cursor = start
    while cursor <= end:
        window_end = min(end, cursor + timedelta(days=350))
        data = _request_json(session, ANNOUNCEMENTS, {
            "pageno": 1, "strCat": "Result", "subcategory": "-1",
            "strPrevDate": cursor.strftime("%Y%m%d"), "strToDate": window_end.strftime("%Y%m%d"),
            "strSearch": "P", "strScrip": scrip_code, "strType": "C",
        })
        for row in data.get("Table", []) if isinstance(data, dict) else []:
            identity = str(row.get("NEWSID") or row.get("ATTACHMENTNAME") or row.get("XML_NAME") or "")
            if identity:
                rows[identity] = row
        cursor = window_end + timedelta(days=1)
    return list(rows.values())


def scan(database: Path = DATABASE, *, years: int = 3, limit: int | None = None,
         delay: float = 0.15, output: Path | None = None) -> dict[str, Any]:
    """Discover BSE annual-result documents for stocks without NSE growth.

    The scan is read-only against the database. Results are saved to JSON so
    filing/PAT parsing can be reviewed before any facts are marked verified.
    """
    db = sqlite3.connect(database, timeout=60)
    db.row_factory = sqlite3.Row
    targets = missing_growth_symbols(db)
    db.close()
    if limit is not None:
        targets = targets[:limit]
    _log(f"BSE scan started: {len(targets)} stocks missing NSE-derived annual earnings growth")
    session = requests.Session()
    securities = _security_map(session, {item["isin"].upper() for item in targets if item["isin"]})
    _log(f"Matched {len(securities)} stocks to official BSE ISIN/scrip codes")
    end = date.today()
    start = end - timedelta(days=365 * years)
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for index, stock in enumerate(targets, 1):
        code = securities.get(stock["isin"].upper(), {}).get("scrip_code", "")
        if not code:
            results.append({**stock, "status": "NO_BSE_SCRIP_MATCH", "filings": []})
            continue
        try:
            announcements = _result_rows(session, code, start, end)
            filings = []
            for row in announcements:
                subject = str(row.get("NEWSSUB", row.get("DT_TM", row.get("HEADLINE", ""))))
                link = str(row.get("ATTACHMENTNAME", row.get("ATTACHMENT", ""))).strip()
                # Retain all result announcements for audit, but mark likely
                # annual result notices for the subsequent PAT extraction pass.
                annual_hint = any(term in subject.lower() for term in
                                  ("annual", "audited", "year ended", "financial results"))
                if link:
                    if link.startswith("http"):
                        source_url = link
                    else:
                        source_url = urljoin("https://www.bseindia.com/xml-data/corpfiling/AttachLive/", link.lstrip("/"))
                    filings.append({
                        "subject": subject,
                        "broadcast_date": row.get("DT_TM", row.get("NEWS_DT", "")),
                        "source_url": source_url,
                        "annual_result_hint": annual_hint,
                        "period_end": row.get("PERIOD", ""),
                    })
            results.append({**stock, "bse_scrip_code": code, "status": "FILINGS_FOUND" if filings else "NO_RESULT_FILINGS",
                            "filings": filings})
        except Exception as exc:  # preserve progress and continue per stock
            errors.append({"symbol": stock["symbol"], "error": f"{type(exc).__name__}: {exc}"})
            results.append({**stock, "bse_scrip_code": code, "status": "REQUEST_FAILED", "filings": []})
        if index % 25 == 0:
            _log(f"Scanned {index}/{len(targets)}; filings found for "
                 f"{sum(item['status'] == 'FILINGS_FOUND' for item in results)} stocks; errors={len(errors)}")
        time.sleep(delay)
    summary = {
        "database": str(database), "target_count": len(targets),
        "bse_scrip_matches": len(securities),
        "stocks_with_result_filings": sum(item["status"] == "FILINGS_FOUND" for item in results),
        "stocks_without_bse_match": sum(item["status"] == "NO_BSE_SCRIP_MATCH" for item in results),
        "request_errors": len(errors), "filing_count": sum(len(item["filings"]) for item in results),
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "note": "Discovery only: no annual PAT values are staged until extracted values, units, basis, and audited periods are verified.",
        "errors": errors, "stocks": results,
    }
    destination = output or ROOT / "data" / "bse_earnings_growth_discovery.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _log(f"BSE discovery complete: {summary['stocks_with_result_filings']} stocks have results; "
         f"{summary['filing_count']} filing links; {summary['request_errors']} request errors; saved {destination}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--years", type=int, default=3, help="Lookback window for BSE result filings")
    parser.add_argument("--limit", type=int, help="Scan only the first N missing-growth stocks")
    parser.add_argument("--delay", type=float, default=0.15, help="Pause between per-stock BSE requests")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = scan(args.database, years=args.years, limit=args.limit, delay=args.delay, output=args.output)
        print(json.dumps({key: value for key, value in result.items() if key not in {"stocks", "errors"}}, sort_keys=True))
    except requests.RequestException as exc:
        _log(f"BSE request failed before scan could complete: {exc}")
        sys.exit(2)


if __name__ == "__main__":
    main()
