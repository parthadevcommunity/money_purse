"""Discover, download and text-extract BSE financial-result PDFs for Value.

PDF extraction is deliberately a review stage. Extracted amounts are never
written as VERIFIED financial facts until period, reporting basis and unit are
explicitly checked.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from value.bse_earnings_growth import HEADERS, SECURITIES, _result_rows as _bse_result_rows
from value.filing_downloader import download_filing
from value.filing_store import ensure_schema, make_filing_id, save_discoveries, utc_now

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "nse_stock_prices.sqlite3"
ATTACHMENT_ROOT = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
PARSER_VERSION = "bse-pdf-text-review-v1"
PERIOD_DATE_RE = re.compile(
    r"(?:\b(20\d{2})-(\d{1,2})-(\d{1,2})\b|"
    r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b|"
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|"
    r"May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember|t)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?),?\s+(20\d{2})\b)", re.I)
MONTHS = {name.lower(): number for number, names in enumerate((
    ("jan", "january"), ("feb", "february"), ("mar", "march"),
    ("apr", "april"), ("may",), ("jun", "june"), ("jul", "july"),
    ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"),
    ("nov", "november"), ("dec", "december")), 1) for name in names}
MONTH_NAMES = "Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember|t)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
MONTH_FIRST_RE = re.compile(rf"\b({MONTH_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?[,]?\s+(20\d{{2}})\b", re.I)
MONTH_YEAR_RE = re.compile(rf"\b({MONTH_NAMES})\s+(20\d{{2}})\b", re.I)
NUMBER_RE = re.compile(r"(?<![A-Za-z])\(?-?\d[\d,]*(?:\.\d+)?\)?")
FINANCIAL_ROW_RE = re.compile(
    r"profit|loss|revenue|income|cash flow|operating activities|investing activities|"
    r"financing activities|borrowings|total assets|equity|capital employed|tax expense|"
    r"depreciation|finance cost|exceptional item|earnings per share", re.I)


def _date_from_text(text: str) -> str | None:
    for match in PERIOD_DATE_RE.finditer(text or ""):
        if match.group(1):
            year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        elif match.group(4):
            day, month, year = int(match.group(4)), int(match.group(5)), int(match.group(6))
        else:
            day, month, year = int(match.group(7)), MONTHS[match.group(8).lower()], int(match.group(9))
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            continue
    month_first = MONTH_FIRST_RE.search(text or "")
    if month_first:
        try:
            return date(int(month_first.group(3)), MONTHS[month_first.group(1).lower()],
                        int(month_first.group(2))).isoformat()
        except ValueError:
            pass
    month_year = MONTH_YEAR_RE.search(text or "")
    if month_year:
        month = MONTHS[month_year.group(1).lower()]
        year = int(month_year.group(2))
        import calendar
        return date(year, month, calendar.monthrange(year, month)[1]).isoformat()
    return None


def _period_end(row: dict[str, Any]) -> str | None:
    candidate = str(row.get("PERIOD") or row.get("Period") or "").strip()
    parsed = _date_from_text(candidate)
    if parsed:
        return parsed
    subject = str(row.get("NEWSSUB") or row.get("HEADLINE") or "")
    dates = [_date_from_text(x) for x in re.split(r"\b(?:and|to)\b", subject, flags=re.I)]
    valid = [value for value in dates if value]
    return valid[-1] if valid else _date_from_text(subject)


def _as_rows(payload: Any) -> list[dict[str, Any]]:
    return payload if isinstance(payload, list) else payload.get("Table", []) if isinstance(payload, dict) else []


def _bse_securities(session: requests.Session, isins: set[str]) -> dict[str, dict[str, str]]:
    response = session.get(SECURITIES, params={
        "scripcode": "", "Group": "", "industry": "", "segment": "Equity", "status": "Active",
    }, headers=HEADERS, timeout=30)
    response.raise_for_status()
    mapped: dict[str, dict[str, str]] = {}
    for row in _as_rows(response.json()):
        isin = str(row.get("ISIN_NUMBER") or row.get("ISIN") or row.get("ISINNO") or "").strip().upper()
        if isin in isins:
            mapped[isin] = {
                "scrip_code": str(row.get("SCRIP_CD") or row.get("SCRIPCODE") or "").strip(),
                "security_name": str(row.get("Issuer_Name") or row.get("Scrip_Name") or "").strip(),
            }
    return mapped


def _target_symbols(db: sqlite3.Connection, explicit: list[str] | None) -> list[dict[str, str]]:
    if explicit is not None:
        values = []
        for symbol in dict.fromkeys(s.upper() for s in explicit):
            row = db.execute("SELECT symbol,isin,company FROM value_stock_universe WHERE symbol=?", (symbol,)).fetchone()
            if row:
                values.append({"symbol": row[0], "isin": row[1] or "", "company": row[2] or ""})
        return values
    rows = db.execute("""SELECT u.symbol,u.isin,u.company
        FROM value_stock_universe u
        WHERE u.active=1 AND NOT EXISTS (
            SELECT 1 FROM value_rendered_filing_imports r
            WHERE r.symbol=u.symbol AND r.status='PARSED'
        )
        ORDER BY u.symbol""").fetchall()
    return [{"symbol": r[0], "isin": r[1] or "", "company": r[2] or ""} for r in rows]


def discover(db: sqlite3.Connection, *, symbols: list[str] | None = None,
             years: int = 1, limit: int | None = None, delay: float = 0.08,
             session: requests.Session | None = None) -> dict[str, int]:
    ensure_schema(db)
    client = session or requests.Session()
    targets = _target_symbols(db, symbols)
    if limit is not None:
        targets = targets[:max(0, limit)]
    mapping = _bse_securities(client, {item["isin"].upper() for item in targets if item["isin"]})
    end = date.today()
    start = end - timedelta(days=365 * max(1, years))
    discovered_count = inserted_count = duplicate_count = amendment_count = 0
    no_match = no_results = failures = 0
    for index, item in enumerate(targets, 1):
        security = mapping.get(item["isin"].upper()) if item["isin"] else None
        if not security or not security["scrip_code"]:
            no_match += 1
            continue
        symbol_filings: list[dict[str, Any]] = []
        try:
            rows = _bse_result_rows(client, security["scrip_code"], start, end)
            attachments = 0
            for row in rows:
                attachment = str(row.get("ATTACHMENTNAME") or row.get("ATTACHMENT") or "").strip()
                if not attachment:
                    continue
                url = attachment if attachment.lower().startswith("https://") else urljoin(ATTACHMENT_ROOT, attachment.lstrip("/"))
                if not urlparse(url).hostname or not urlparse(url).hostname.endswith("bseindia.com"):
                    continue
                subject = str(row.get("NEWSSUB") or row.get("HEADLINE") or "").strip()
                filing_date = str(row.get("DT_TM") or row.get("NEWS_DT") or "")[:10] or None
                period_end = _period_end(row)
                filing = {
                    "symbol": item["symbol"], "isin": item["isin"],
                    "company_name": item["company"] or security["security_name"],
                    "filing_type": "BSE Financial Results", "reporting_period": period_end,
                    "filing_date": filing_date, "source_url": url, "document_url": url,
                    "announcement_subject": subject, "consolidation": None,
                }
                filing["filing_id"] = make_filing_id(filing)
                existing = db.execute("SELECT filing_id FROM value_filing_registry WHERE source_url=?", (url,)).fetchone()
                if existing:
                    db.execute("""UPDATE value_filing_registry SET
                        reporting_period=COALESCE(?,reporting_period),filing_date=COALESCE(?,filing_date),
                        announcement_subject=?,revision_remarks=NULL
                        WHERE filing_id=?""", (period_end, filing_date, subject, existing[0]))
                else:
                    symbol_filings.append(filing)
                discovered_count += 1
                attachments += 1
            if attachments == 0:
                no_results += 1
        except (requests.RequestException, ValueError, KeyError) as error:
            failures += 1
            db.execute("""INSERT INTO value_filing_registry(
                filing_id,symbol,isin,company_name,filing_type,source_url,status,discovered_at,error_message
                ) VALUES(?,?,?,?,?,'','DISCOVERY_FAILED',?,?)
                ON CONFLICT(filing_id) DO UPDATE SET status='DISCOVERY_FAILED',error_message=excluded.error_message""",
                (hashlib.sha256(f"bse-discovery|{item['symbol']}|{end}".encode()).hexdigest(),
                 item["symbol"], item["isin"], item["company"], "BSE Financial Results", utc_now(),
                 f"{type(error).__name__}: {error}"))
        inserted, duplicates, amendments = save_discoveries(db, symbol_filings)
        db.commit()
        inserted_count += inserted
        duplicate_count += duplicates
        amendment_count += amendments
        if index % 25 == 0:
            print(f"BSE filing discovery: {index}/{len(targets)} companies; "
                  f"{discovered_count} attachments seen", flush=True)
        if delay:
            time.sleep(delay)
    return {"target_symbols": len(targets), "bse_scrip_matches": len(mapping),
            "filings_discovered": discovered_count, "inserted": inserted_count,
            "already_known": duplicate_count, "amendments": amendment_count,
            "no_bse_scrip": no_match, "no_result_attachments": no_results,
            "request_failures": failures}


def ensure_parse_schema(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS value_bse_pdf_extractions(
        filing_id TEXT PRIMARY KEY, parser_version TEXT NOT NULL, page_count INTEGER,
        extracted_text TEXT NOT NULL, candidates_json TEXT NOT NULL,
        parse_status TEXT NOT NULL, parsed_at TEXT NOT NULL,
        FOREIGN KEY(filing_id) REFERENCES value_filing_registry(filing_id))""")


def _row_candidates(text: str) -> list[dict[str, Any]]:
    candidates = []
    for line in text.splitlines():
        cleaned = " ".join(line.split())
        if not cleaned or not FINANCIAL_ROW_RE.search(cleaned):
            continue
        values = [token.replace(",", "") for token in NUMBER_RE.findall(cleaned)]
        if values:
            candidates.append({"label_and_raw_line": cleaned[:600], "numeric_tokens": values,
                               "status": "REVIEW_REQUIRED"})
    return candidates


def parse_downloaded_pdf(db: sqlite3.Connection, filing_id: str) -> dict[str, Any]:
    """Extract searchable text and financial-row candidates; never auto-verify facts."""
    ensure_schema(db)
    ensure_parse_schema(db)
    row = db.execute("SELECT symbol,original_path,source_url FROM value_filing_registry WHERE filing_id=?", (filing_id,)).fetchone()
    if not row or not row[1]:
        raise ValueError("Filing must be downloaded before parsing")
    path = Path(row[1])
    if not path.is_absolute():
        path = ROOT / path
    if not path.is_file():
        raise FileNotFoundError(path)
    payload = path.read_bytes()
    if not payload.startswith(b"%PDF-"):
        raise ValueError("Downloaded BSE attachment is not a PDF")
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    document = pymupdf.open(stream=payload, filetype="pdf")
    text = "\n".join(page.get_text("text") for page in document)
    candidates = _row_candidates(text)
    if not text.strip():
        status = "OCR_REQUIRED"
    elif not candidates:
        status = "TEXT_EXTRACTED_NO_FINANCIAL_ROWS"
    else:
        status = "REVIEW_REQUIRED"
    metadata = {
        "symbol": row[0], "source_url": row[2], "sha256": hashlib.sha256(payload).hexdigest(),
        "page_count": len(document), "detected_period_ends": sorted(set(
            match.group(0) for match in PERIOD_DATE_RE.finditer(text)), reverse=True)[:20],
        "basis_markers": {"standalone": len(re.findall(r"standalone", text, re.I)),
                          "consolidated": len(re.findall(r"consolidated", text, re.I))},
        "warning": "Extracted PDF text is a candidate only; confirm reporting table, basis, period, units and audit status.",
    }
    db.execute("""INSERT INTO value_bse_pdf_extractions(
        filing_id,parser_version,page_count,extracted_text,candidates_json,parse_status,parsed_at
        ) VALUES(?,?,?,?,?,?,?) ON CONFLICT(filing_id) DO UPDATE SET
        parser_version=excluded.parser_version,page_count=excluded.page_count,
        extracted_text=excluded.extracted_text,candidates_json=excluded.candidates_json,
        parse_status=excluded.parse_status,parsed_at=excluded.parsed_at""",
        (filing_id, PARSER_VERSION, len(document), text, json.dumps({"metadata": metadata, "rows": candidates}, ensure_ascii=False), status, utc_now()))
    db.execute("UPDATE value_filing_registry SET status='INSPECTED',inspected_at=?,error_message=NULL WHERE filing_id=?",
               (datetime.now(timezone.utc).isoformat(timespec="seconds"), filing_id))
    db.commit()
    # Keep parsed text/candidates and the original SHA-256/source URL in SQLite.
    # The binary is discarded only after searchable text was safely committed;
    # OCR-only documents stay on disk so a later OCR pass can use them.
    if text.strip() and status != "OCR_REQUIRED":
        path.unlink(missing_ok=True)
        db.execute("UPDATE value_filing_registry SET original_path=NULL WHERE filing_id=?", (filing_id,))
        db.commit()
    return {"filing_id": filing_id, "symbol": row[0], "pages": len(document),
            "financial_rows": len(candidates), "status": status}


def run(database: Path = DATABASE, *, symbols: list[str] | None = None,
        years: int = 1, limit: int | None = None, delay: float = 0.08,
        parse: bool = True, retry_failed: bool = False) -> dict[str, Any]:
    db = sqlite3.connect(database, timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    selected = _target_symbols(db, symbols)
    if limit is not None:
        selected = selected[:max(0, limit)]
    selected_symbols = [item["symbol"] for item in selected]
    discovery = discover(db, symbols=selected_symbols, years=years, delay=delay)
    statuses = "('DISCOVERED','FETCH_FAILED')" if retry_failed else "('DISCOVERED')"
    query = ("SELECT filing_id,symbol,status FROM value_filing_registry "
             f"WHERE filing_type='BSE Financial Results' AND status IN {statuses}")
    params: tuple[Any, ...] = ()
    if symbols is not None or limit is not None:
        if selected_symbols:
            query += f" AND symbol IN ({','.join('?' for _ in selected_symbols)})"
            params = tuple(s.upper() for s in selected_symbols)
        else:
            query += " AND 1=0"
    filings = db.execute(query + " ORDER BY filing_date, symbol", params).fetchall()
    downloaded = failed = parsed = 0
    for filing in filings:
        result = download_filing(db, filing["filing_id"], retries=2, timeout=35)
        if result["status"] != "DOWNLOADED":
            failed += 1
            db.execute("UPDATE value_filing_registry SET status='FETCH_FAILED' WHERE filing_id=?",
                       (filing["filing_id"],))
            db.commit()
            continue
        downloaded += 1
        if parse:
            try:
                parse_downloaded_pdf(db, filing["filing_id"])
                parsed += 1
            except Exception as error:
                db.execute("UPDATE value_filing_registry SET status='DOWNLOADED',error_message=? WHERE filing_id=?",
                           (f"PDF parse: {type(error).__name__}: {error}", filing["filing_id"]))
    db.commit()
    db.close()
    return {"discovery": discovery, "downloaded": downloaded,
            "download_failures": failed, "pdfs_parsed_to_review": parsed,
            "note": "PDF extraction is review-only; it does not write verified financial facts."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--symbol", action="append", help="Limit to these symbols; repeat as needed")
    parser.add_argument("--years", type=int, default=1)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--delay", type=float, default=0.08)
    parser.add_argument("--discover-only", action="store_true", help="Save filing metadata without downloading PDFs")
    parser.add_argument("--retry-failed", action="store_true", help="Retry previously failed BSE attachments")
    args = parser.parse_args()
    if args.discover_only:
        with sqlite3.connect(args.database, timeout=60) as db:
            print(json.dumps(discover(db, symbols=args.symbol, years=args.years,
                                      limit=args.limit, delay=args.delay), indent=2))
    else:
        print(json.dumps(run(args.database, symbols=args.symbol, years=args.years,
                             limit=args.limit, delay=args.delay,
                             retry_failed=args.retry_failed), indent=2))


if __name__ == "__main__":
    main()
