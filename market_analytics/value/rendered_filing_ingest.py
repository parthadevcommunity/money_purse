"""Collect latest public NSE iXBRL renderings into review-only SQLite staging.

The NSE page loads filing metadata from its public JSON feed, then links to a
human-readable iXBRL HTML page. This collector keeps those parsed rows and
derived values in a separate REVIEW table; it never promotes values into the
accepted financials, snapshots, ranks, or Momentum tables.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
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


from market_analytics import PROJECT_ROOT
from market_analytics.financial_metrics import calculate_debt_equity

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
NSE_BASE = "https://www.nseindia.in"
INTEGRATED_API = NSE_BASE + "/api/integrated-filing-results"
PAGE_SIZE = 2000
PARSER_VERSION = "rendered-rows-v10-flow-start-context"
ALIASES = {
    "operating_cash_flow": {
        "netcashflowsfromusedinoperatingactivities",
        "netcashflowfromoperatingactivities",
        "netcashgeneratedfromoperatingactivities",
    },
    "capex_ppe": {"purchaseofpropertyplantandequipment",
                  "expenditureonpropertyplantequipment"},
    "capex_intangible": {"purchaseofintangibleassets", "expenditureonintangibleassets"},
    "capex_intangible_development": {"purchaseofintangibleassetsunderdevelopment",
                                     "expenditureonintangibleassetsunderdevelopment"},
    "capex_combined": {"expenditureforpropertyplantequipmentspectrumandotherintangibleassets",
                       "purchaseofpropertyplantequipmentspectrumandotherintangibleassets"},
    "capex_other": {"purchaseofinvestmentproperty", "purchaseofgoodwill",
                    "purchaseofbiologicalassetsexceptbearerplants"},
    "ppe_disposal_proceeds": {"proceedsfromsalesofpropertyplantequipment",
                               "proceedsfromsalesofpropertyplantandequipment",
                               "proceedsfromsaleofpropertyplantequipment",
                               "proceedsfromsaleoffixedassets"},
    "debt_current": {"borrowingscurrent"},
    "debt_noncurrent": {"borrowingsnoncurrent"},
    "debt_direct": {"borrowingsotherthandebtsecurities"},
    "total_equity": {"totalequity"},
    "equity_attributable_to_owners": {"equityattributabletoownersofparent",
                                      "equityattributabletoownersofthecompany",
                                      "totalequityattributabletoownersofparent"},
    "cash": {"cashandcashequivalents"},
    "other_bank_balances": {"bankbalanceotherthancashandcashequivalents",
                             "bankbalanceotherthanaabove"},
    "lease_liabilities": {"leaseliabilities", "leaseliability"},
    "lease_liabilities_current": {"leaseliabilitiescurrent", "currentleaseliabilities"},
    "lease_liabilities_noncurrent": {"leaseliabilitiesnoncurrent", "noncurrentleaseliabilities"},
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
    error_message TEXT,
    validation_status TEXT NOT NULL DEFAULT 'PENDING',
    extraction_confidence TEXT NOT NULL DEFAULT 'LOW',
    quality_flags_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_rendered_import_symbol_date
    ON value_rendered_filing_imports(symbol, period_end DESC, filing_date DESC);
"""


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    columns = {row[1] for row in db.execute("PRAGMA table_info(value_rendered_filing_imports)")}
    for name, kind in (("validation_status", "TEXT NOT NULL DEFAULT 'PENDING'"),
                       ("extraction_confidence", "TEXT NOT NULL DEFAULT 'LOW'"),
                       ("quality_flags_json", "TEXT NOT NULL DEFAULT '[]'")):
        if name not in columns:
            db.execute(f"ALTER TABLE value_rendered_filing_imports ADD COLUMN {name} {kind}")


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


def _candidate_rows_from_extracted(extracted: list[dict[str, Any]],
                                  filing_period_end: str | None = None) -> dict[str, list[dict[str, Any]]]:
    # Older staged rows predate persisted period contexts. Reconstruct context
    # from their own date-start/date-end rows before selecting any facts.
    period_columns: dict[str, dict[str, list[str]]] = {}
    liability_scope: dict[str, str] = {}
    def base_section(section: str) -> str:
        return re.sub(r"\s*/\s*(?:current|non-current) liabilities$", "", section,
                      flags=re.IGNORECASE)
    for row in extracted:
        section_base = base_section(row.get("section", ""))
        label_key = _canonical(row.get("label", ""))
        if label_key == "borrowingsnoncurrent":
            liability_scope[section_base] = "non-current liabilities"
        elif label_key == "borrowingscurrent":
            liability_scope[section_base] = "current liabilities"
        elif label_key in {"currentliabilities", "currentfinancialliabilities"}:
            liability_scope[section_base] = "current liabilities"
        elif label_key in {"noncurrentliabilities", "noncurrentfinancialliabilities"}:
            liability_scope[section_base] = "non-current liabilities"
        elif label_key in {"leaseliabilities", "leaseliability"}:
            scope = liability_scope.get(section_base)
            if scope and not row.get("section", "").endswith(scope):
                row["section"] = f"{section_base} / {scope}"
        label = _canonical(row.get("label", ""))
        if label not in {"dateofstartofreportingperiod", "dateofendofreportingperiod"}:
            continue
        kind = "start" if label == "dateofstartofreportingperiod" else "end"
        period_columns.setdefault(base_section(row.get("section", "")), {})[kind] = row.get("raw_values", [])
    def normalize_contexts(row: dict[str, Any], contexts: list[str | None]) -> list[str | None]:
        section = str(row.get("section", "")).casefold()
        balance_sheet = any(term in section for term in ("asset and liabilit", "balance sheet"))
        annual_filing = bool(filing_period_end and filing_period_end.endswith("-03-31"))
        normalized: list[str | None] = []
        for context in contexts:
            if balance_sheet:
                context = {
                    "current_ytd": "current_balance", "current_quarter": "current_balance",
                    "fy": "current_balance", "previous_ytd": "previous_balance",
                    "previous_year_quarter": "previous_balance",
                }.get(context, context)
            elif annual_filing and context == "current_ytd":
                # In a March 31 annual filing, the current YTD flow is the
                # audited full-year flow required by the TTM calculation.
                context = "fy"
            normalized.append(context)
        return normalized

    for row in extracted:
        existing_contexts = row.get("column_contexts", [])
        if any(existing_contexts):
            row["column_contexts"] = normalize_contexts(row, existing_contexts)
            continue
        section_dates = period_columns.get(base_section(row.get("section", "")), {})
        starts, ends = section_dates.get("start", []), section_dates.get("end", [])
        contexts: list[str | None] = []
        for index, _ in enumerate(row.get("raw_values", [])):
            start = _date_key(starts[index]) if index < len(starts) else None
            end = _date_key(ends[index]) if index < len(ends) else None
            context = None
            if start and end:
                try:
                    end_date = datetime.strptime(end, "%Y-%m-%d").date()
                    start_date = datetime.strptime(start, "%Y-%m-%d").date()
                    fy_start = datetime(end_date.year if end_date.month >= 4 else end_date.year - 1, 4, 1).date()
                    if start_date == fy_start:
                        context = "fy" if end_date.month == 3 and end_date.day == 31 else "current_ytd"
                    else:
                        context = "current_quarter"
                    if filing_period_end:
                        filing_year = datetime.strptime(_date_key(filing_period_end), "%Y-%m-%d").year
                        if end_date.year == filing_year - 1:
                            context = "previous_ytd" if start_date.month == 4 and start_date.year == end_date.year else "previous_year_quarter"
                        elif end_date.year < filing_year - 1:
                            context = "previous_ytd" if start_date.month == 4 and start_date.year == end_date.year else "previous_year_quarter"
                        elif any(term in row.get("section", "").casefold()
                                 for term in ("asset and liabilit", "balance sheet")):
                            context = "current_balance"
                        if end_date.year == filing_year - 1 and any(
                                term in row.get("section", "").casefold()
                                for term in ("asset and liabilit", "balance sheet")):
                            context = "previous_balance"
                except ValueError:
                    context = None
            contexts.append(context)
        row["column_contexts"] = normalize_contexts(row, contexts)
    candidates: dict[str, list[dict[str, Any]]] = {name: [] for name in ALIASES}
    for row in extracted:
        canonical_label = _canonical(row["label"])
        for field, labels in ALIASES.items():
            matches_label = canonical_label in labels
            if field == "total_equity" and re.fullmatch(r"totalequity[a-z]", canonical_label):
                matches_label = True
            if matches_label:
                # Keep null placeholders so numeric values stay aligned with
                # their original table columns and period contexts.
                values = row["numeric_values"]
                candidates[field].append({
                    "label": row["label"], "section": row["section"],
                    "raw_values": row["raw_values"], "numeric_values": values,
                    "column_contexts": row.get("column_contexts", []),
                })
    return candidates


def _filing_row_metadata(extracted: list[dict[str, Any]],
                         filing_period_end: str | None = None) -> dict[str, Any]:
    _candidate_rows_from_extracted(extracted, filing_period_end)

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
    if not ytd_audit:
        # Integrated Filing XBRL renderings commonly omit "year to date" from
        # the audit-status label. In the Financial Results table, identical
        # statuses across its displayed columns are unambiguous. For a March
        # year end, the last displayed status is the audited FY column; when
        # interim columns disagree, keep the status unknown rather than guess.
        candidates: list[list[str]] = []
        for row in extracted:
            label = _canonical(row.get("label", ""))
            section = str(row.get("section", "")).casefold()
            if ("auditedorunaudited" not in label or "financial results" not in section
                    or "year to date" in label):
                continue
            statuses = [value.strip().casefold() for value in row.get("raw_values", [])
                        if value and value.strip().casefold() in {"audited", "unaudited"}]
            if statuses:
                candidates.append(statuses)
        year_end = bool(filing_period_end and _date_key(filing_period_end).endswith("-03-31"))
        for statuses in candidates:
            if year_end:
                ytd_audit = statuses[-1].title()
                break
            if len(set(statuses)) == 1:
                ytd_audit = statuses[0].title()
                break
    quarter_audit = row_value(lambda label: "auditedorunaudited" in label and "quarterended" in label)
    flow_start = row_value(lambda label: label == "dateofstartofreportingperiod", "cash flow")
    if not flow_start:
        expected_context = "fy" if _date_key(filing_period_end).endswith("-03-31") else "current_ytd"
        starts: set[str] = set()
        for row in extracted:
            if (_canonical(row.get("label", "")) != "dateofstartofreportingperiod"
                    or "financial results" not in str(row.get("section", "")).casefold()):
                continue
            contexts = row.get("column_contexts", [])
            for index, raw in enumerate(row.get("raw_values", [])):
                if index < len(contexts) and contexts[index] == expected_context:
                    normalized = _date_key(raw)
                    if normalized:
                        starts.add(normalized)
        if len(starts) == 1:
            flow_start = next(iter(starts))
    reporting_quarter = row_value(lambda label: label == "reportingquarter")
    return {
        "audit_status_ytd": ytd_audit,
        "audit_status_quarter": quarter_audit,
        "reporting_quarter": reporting_quarter,
        "flow_period_start": _date_key(flow_start) if flow_start else None,
    }


def _presentation_currency_scale(extracted: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """Read an explicit presentation currency/unit when it is shown as a fact row."""
    for row in extracted:
        if _canonical(str(row.get("label", ""))) != "descriptionofpresentationcurrency":
            continue
        for raw in row.get("raw_values", []):
            value = " ".join(str(raw).split())
            if not value:
                continue
            currency = "INR" if re.search(r"\bINR\b|Indian Rupee|Rupees|\bRs\.?\b|₹", value, re.I) else None
            if re.search(r"\bin\s+actuals?\b", value, re.I):
                return currency, "INR"
            if re.search(r"\bin\s+lakhs?\b", value, re.I):
                return currency, "LAKHS"
            if re.search(r"\bin\s+crores?\b", value, re.I):
                return currency, "CRORES"
            if re.search(r"\bin\s+thousands?\b", value, re.I):
                return currency, "THOUSANDINR"
    return None, None


def _expanded_cells(tr) -> list[str]:
    """Expand table spans so a data column inherits its grouped header text."""
    expanded: list[str] = []
    for cell in tr.find_all(["th", "td"], recursive=False):
        text = " ".join(cell.get_text(" ", strip=True).split())
        try:
            span = max(1, int(cell.get("colspan", 1)))
        except (TypeError, ValueError):
            span = 1
        expanded.extend([text] * span)
    return expanded


def _classify_period_context(text: str, filing_period_end: str | None) -> str | None:
    folded = " ".join(text.casefold().split())
    dates = re.findall(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b", text)
    parsed_dates = [_date_key(value.replace("/", "-")) for value in dates]
    current_end = _date_key(filing_period_end)
    current_date = datetime.strptime(current_end, "%Y-%m-%d").date() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", current_end or "") else None
    previous_year_end = (current_date.replace(year=current_date.year - 1).isoformat()
                         if current_date else None)
    if any(term in folded for term in ("previous year", "previous period", "corresponding period")):
        return "previous_ytd" if "year to date" in folded or "ytd" in folded else "previous_year_quarter"
    if "year to date" in folded or re.search(r"\bytd\b", folded):
        if previous_year_end and previous_year_end in parsed_dates:
            return "previous_ytd"
        return "current_ytd"
    if "year ended" in folded:
        return "fy"
    if any(term in folded for term in ("as at", "as on")) and parsed_dates:
        return "current_balance" if current_end and current_end in parsed_dates else "previous_balance"
    if current_end and current_end in parsed_dates:
        return "current_balance" if "as at" in folded or "as on" in folded else "current_quarter"
    if previous_year_end and previous_year_end in parsed_dates:
        return "previous_balance" if "as at" in folded or "as on" in folded else "previous_year_quarter"
    if "3 months/ 6 months" in folded or "3 months / 6 months" in folded:
        return "current_quarter"
    return None


def _parsed_rows_and_metadata(html: str, filing_period_end: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    extracted: list[dict[str, Any]] = []
    active_section = ""
    for node in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "table"]):
        if node.name != "table":
            heading = " ".join(node.get_text(" ", strip=True).split())
            if not _canonical(heading).startswith("amountin"):
                active_section = heading
            continue
        table_rows = node.find_all("tr")
        header_rows: list[list[str]] = []
        row_scope = ""
        period_start_columns: list[str] = []
        period_end_columns: list[str] = []
        for tr in table_rows:
            cells = tr.find_all(["th", "td"], recursive=False)
            if len(cells) < 2:
                continue
            texts = [" ".join(cell.get_text(" ", strip=True).split()) for cell in cells]
            expanded = _expanded_cells(tr)
            label_index = next((i for i, text in enumerate(texts)
                                if text and not re.fullmatch(r"\(?[A-Za-z0-9]+\)?", text)), None)
            if label_index is None:
                continue
            label = texts[label_index]
            canonical_label = _canonical(label)
            if canonical_label in {"currentliabilities", "currentfinancialliabilities"}:
                row_scope = "current liabilities"
            elif canonical_label in {"noncurrentliabilities", "noncurrentfinancialliabilities"}:
                row_scope = "non-current liabilities"
            value_texts = texts[label_index + 1:]
            if not any(value_texts):
                continue
            numeric_texts = [value for value in value_texts if _decimal(value) is not None]
            if not numeric_texts:
                header_rows.append(expanded)
                if canonical_label == "dateofstartofreportingperiod":
                    period_start_columns = value_texts
                elif canonical_label == "dateofendofreportingperiod":
                    period_end_columns = value_texts
                extracted.append({"section": " / ".join(part for part in (active_section, row_scope) if part),
                                  "label": label, "raw_values": value_texts,
                                  "numeric_values": [None for _ in value_texts],
                                  "column_contexts": [_classify_period_context(value, filing_period_end)
                                                      for value in value_texts]})
                continue
            # In NSE renderings a column header may share a row with its
            # textual label (e.g. "Date of end of reporting period"). Retain
            # that row as a header hint for subsequent facts.
            if label_index < len(expanded) and any(_classify_period_context(cell, filing_period_end)
                                                    for cell in expanded):
                header_rows.append(expanded)
                continue
            contexts: list[str | None] = []
            # Header columns align to the table's physical columns; retain the
            # trailing value columns to handle NSE's optional sequence column.
            for offset, value in enumerate(value_texts):
                physical_col = label_index + 1 + offset
                pieces = [row[physical_col] for row in header_rows if physical_col < len(row) and row[physical_col]]
                if physical_col < len(expanded) and expanded[physical_col]:
                    pieces.append(expanded[physical_col])
                header_text = " | ".join(pieces)
                context = _classify_period_context(header_text, filing_period_end)
                source_index = offset
                start_date = _date_key(period_start_columns[source_index]) if source_index < len(period_start_columns) else None
                end_date = _date_key(period_end_columns[source_index]) if source_index < len(period_end_columns) else None
                if start_date and end_date:
                    target_end = _date_key(filing_period_end)
                    end_obj = None
                    try:
                        end_obj = datetime.strptime(end_date, "%Y-%m-%d").date()
                        fy_start = datetime(end_obj.year if end_obj.month >= 4 else end_obj.year - 1, 4, 1).date().isoformat()
                    except ValueError:
                        fy_start = None
                    if end_date == target_end:
                        context = "current_ytd" if start_date == fy_start else "current_quarter"
                    elif target_end and end_obj and end_obj.year == datetime.strptime(target_end, "%Y-%m-%d").year - 1:
                        previous_fy_start = datetime(end_obj.year, 4, 1).date().isoformat()
                        context = "previous_ytd" if start_date == previous_fy_start else "previous_year_quarter"
                contexts.append(context)
            extracted.append({
                "section": " / ".join(part for part in (active_section, row_scope) if part), "label": label,
                "raw_values": value_texts,
                "numeric_values": [str(number) if (number := _decimal(value)) is not None else None
                                   for value in value_texts],
                "column_contexts": contexts,
            })
            # Keep rows with numeric facts out of the header stack.
    all_text = " ".join(soup.stripped_strings)
    currency = "INR" if re.search(r"\bINR\b|Indian Rupee|Rupees|\bRs\.?\b|₹", all_text, re.I) else None
    scale = None
    scale_match = re.search(r"(?:Amount\s+in|\(\s*Rs\.?\s+in)\s*\(([^)]+)\)", all_text, re.I)
    if scale_match:
        scale = _canonical(scale_match.group(1)).upper()
    else:
        unit_match = re.search(r"\b(?:INR|Rs\.?|₹)\s*(in\s+)?(lakhs?|crores?|thousand(?:s)?(?:\s+of\s+rupees)?)\b", all_text, re.I)
        if unit_match:
            scale = _canonical(unit_match.group(2)).upper()
    if not scale or not currency:
        row_currency, row_scale = _presentation_currency_scale(extracted)
        currency = currency or row_currency
        scale = scale or row_scale

    candidate_rows = _candidate_rows_from_extracted(extracted, filing_period_end)
    metadata = {
        "currency": currency,
        "scale": scale,
        "filing_period_end": _date_key(filing_period_end) if filing_period_end else None,
        "statement_basis": (
            "consolidated" if re.search(r"Nature of report standalone or consolidated\s+Consolidated", all_text, re.I)
            else "standalone" if re.search(r"Nature of report standalone or consolidated\s+Standalone", all_text, re.I)
            else None
        ),
        **_filing_row_metadata(extracted, filing_period_end),
    }
    return extracted, {"metadata": metadata,
                       "candidate_rows": candidate_rows}


def parse_rendered_filing(html: str, filing_period_end: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse all visible table rows while preserving source labels and values."""
    return _parsed_rows_and_metadata(html, filing_period_end)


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
    """Return latest filing per symbol and basis, retaining both bases."""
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
    return {f"{symbol}|{basis}": record for basis, items in by_basis.items()
            for symbol, record in items.items()}


def _filing_key(symbol: str, url: str) -> str:
    return hashlib.sha256(f"{symbol.upper()}|{url}".encode()).hexdigest()


def _normalize_to_crore(value: Decimal | None, currency: str | None,
                        scale: str | None) -> tuple[Decimal | None, Decimal | None]:
    """Return INR crore and multiplier only for explicit INR scales."""
    if value is None or (currency or "").upper() not in {"INR", "INDIAN RUPEE", "RUPEES"}:
        return None, None
    unit = _canonical(scale or "")
    factors = {"inr": Decimal("0.0000001"), "rupees": Decimal("0.0000001"),
               "thousandinr": Decimal("0.0001"), "thousandrupees": Decimal("0.0001"),
               "thousands": Decimal("0.0001"), "lakh": Decimal("0.01"),
               "lakhs": Decimal("0.01"), "crore": Decimal(1), "crores": Decimal(1)}
    factor = factors.get(unit)
    return (value * factor, factor) if factor is not None else (None, None)


def _resolve_fact(rows: list[dict[str, Any]], field: str, *, flow: bool,
                  period: str = "current_ytd", section_filter: str | None = None) -> tuple[Decimal | None, dict[str, Any]]:
    """Resolve a fact only when its reporting column can be identified."""
    matches = rows.get(field, [])
    preferred = [r for r in matches if ("cash flow" in r.get("section", "").casefold())] if flow else [
        r for r in matches if any(term in r.get("section", "").casefold()
                                  for term in ("asset and liabilit", "balance sheet"))]
    candidates = preferred or matches
    if section_filter:
        candidates = [r for r in candidates if section_filter.casefold() in r.get("section", "").casefold()]
    selected: list[tuple[Decimal, dict[str, Any], int]] = []
    for row in candidates:
        for index, raw in enumerate(row.get("numeric_values", [])):
            if raw is None:
                continue
            contexts = row.get("column_contexts", [])
            context = contexts[index] if index < len(contexts) else None
            if context == period:
                selected.append((Decimal(raw), row, index))
            elif context is None and len([v for v in row.get("numeric_values", []) if v is not None]) == 1:
                # A single data column has no competing period to confuse; the
                # source filing's period metadata supplies its context.
                selected.append((Decimal(raw), row, index))
    facts = {item[0] for item in selected}
    if len(facts) == 1:
        value = next(iter(facts))
        row, index = selected[0][1], selected[0][2]
        raw_value = row.get("raw_values", [])[index] if index < len(row.get("raw_values", [])) else str(value)
        return value, {"status": "AVAILABLE", "period_context": period,
                       "label": row.get("label"), "section": row.get("section"),
                       "raw_value": raw_value, "raw_values": row.get("raw_values"),
                       "column_contexts": row.get("column_contexts", [])}
    if len(facts) > 1:
        return None, {"status": "AMBIGUOUS", "candidate_values": [str(v) for v in sorted(facts)]}
    return None, {"status": "MISSING" if not candidates else "PERIOD_MISMATCH",
                  "candidate_count": len(candidates)}


def _candidate_metrics(parsed: dict[str, Any], price_row: tuple[Any, Any] | None) -> dict[str, Any]:
    rows = parsed["candidate_rows"]
    metadata = parsed.get("metadata", {})
    fields = ("operating_cash_flow", "capex_ppe", "capex_intangible",
              "capex_intangible_development", "capex_combined",
              "capex_other", "ppe_disposal_proceeds", "debt_current", "debt_noncurrent",
              "debt_direct", "total_equity", "equity_attributable_to_owners", "cash",
              "other_bank_balances", "lease_liabilities", "lease_liabilities_current",
              "lease_liabilities_noncurrent", "paid_up_share_capital", "face_value")
    values: dict[str, Decimal | None] = {}
    facts: dict[str, Any] = {}
    flow_fields = {"operating_cash_flow", "capex_ppe", "capex_intangible",
                   "capex_intangible_development", "capex_combined",
                   "capex_other", "ppe_disposal_proceeds"}
    filing_end = _date_key(metadata.get("filing_period_end"))
    annual_flow_context = bool(filing_end and filing_end.endswith("-03-31"))
    for field in fields:
        if field in {"lease_liabilities", "lease_liabilities_current", "lease_liabilities_noncurrent"}:
            continue
        period_context = (("fy" if annual_flow_context else "current_ytd") if field in flow_fields
                          else "current_ytd" if field in {"paid_up_share_capital", "face_value"}
                          else "current_balance")
        values[field], facts[field] = _resolve_fact(rows, field, flow=field in flow_fields,
                                                   period=period_context)
    generic_lease_rows = rows.get("lease_liabilities", [])
    lease_current_rows = [row for row in generic_lease_rows
                          if "current liabilities" in row.get("section", "").casefold()
                          and "non-current liabilities" not in row.get("section", "").casefold()]
    lease_noncurrent_rows = [row for row in generic_lease_rows
                             if "non-current liabilities" in row.get("section", "").casefold()]
    current_explicit, current_explicit_fact = _resolve_fact(rows, "lease_liabilities_current", flow=False,
                                                            period="current_balance")
    noncurrent_explicit, noncurrent_explicit_fact = _resolve_fact(rows, "lease_liabilities_noncurrent", flow=False,
                                                                  period="current_balance")
    current_from_generic, current_generic_fact = _resolve_fact({"lease_liabilities": lease_current_rows},
                                                                "lease_liabilities", flow=False,
                                                                period="current_balance")
    noncurrent_from_generic, noncurrent_generic_fact = _resolve_fact({"lease_liabilities": lease_noncurrent_rows},
                                                                     "lease_liabilities", flow=False,
                                                                     period="current_balance")
    values["lease_liabilities_current"] = current_explicit if current_explicit is not None else current_from_generic
    values["lease_liabilities_noncurrent"] = noncurrent_explicit if noncurrent_explicit is not None else noncurrent_from_generic
    facts["lease_liabilities_current"] = current_explicit_fact if current_explicit is not None else current_generic_fact
    facts["lease_liabilities_noncurrent"] = noncurrent_explicit_fact if noncurrent_explicit is not None else noncurrent_generic_fact
    values["lease_liabilities"] = None
    facts["lease_liabilities"] = {"status": "COMPONENTS_CAPTURED" if
                                   values["lease_liabilities_current"] is not None and values["lease_liabilities_noncurrent"] is not None
                                   else "MISSING_OR_INCOMPLETE"}

    flags: list[str] = []
    currency, scale = metadata.get("currency"), metadata.get("scale")
    if _normalize_to_crore(Decimal(1), currency, scale)[0] is None:
        flags.append("UNIT_UNKNOWN_OR_AMBIGUOUS")
    # Normalize spend items to positive CapEx. Prefer a clearly-labelled
    # combined line; otherwise sum separately disclosed categories.
    capex_components: dict[str, Decimal | None] = {key: values.get(key) for key in
                                                   ("capex_ppe", "capex_intangible",
                                                    "capex_intangible_development", "capex_other")}
    if values.get("capex_combined") is not None:
        capex_raw = abs(values["capex_combined"])
        capex_definition = ["combined_ppe_spectrum_intangible"]
        component_total = sum((abs(v) for v in capex_components.values() if v is not None), Decimal(0))
        if component_total and component_total != capex_raw:
            flags.append("CAPEX_COMBINED_COMPONENT_CONFLICT")
    else:
        capex_raw = sum((abs(v) for v in capex_components.values() if v is not None), Decimal(0))
        capex_definition = [key for key, value in capex_components.items() if value is not None]
        if not capex_definition:
            capex_raw = None
            flags.append("CAPEX_MISSING")
    for key in capex_components:
        if capex_components[key] is not None:
            capex_components[key] = abs(capex_components[key])
    values["capex"] = capex_raw

    debt_parts = [values.get("debt_current"), values.get("debt_noncurrent")]
    if all(v is not None for v in debt_parts):
        debt = debt_parts[0] + debt_parts[1]
    elif values.get("debt_direct") is not None and all(v is None for v in debt_parts):
        debt = values["debt_direct"]
    else:
        debt = None
        flags.append("DEBT_COMPONENTS_INCOMPLETE_OR_AMBIGUOUS")
    equity, owners_equity, cash = values.get("total_equity"), values.get("equity_attributable_to_owners"), values.get("cash")
    ppe_disposals, ocf = values.get("ppe_disposal_proceeds"), values.get("operating_cash_flow")
    fcf = ocf - capex_raw if ocf is not None and capex_raw is not None else None
    fcf_after_disposals = fcf + ppe_disposals if fcf is not None and ppe_disposals is not None else None
    debt_equity = calculate_debt_equity(debt, equity)
    lease_current, lease_noncurrent = values.get("lease_liabilities_current"), values.get("lease_liabilities_noncurrent")
    if lease_current is not None and lease_noncurrent is not None:
        leases = lease_current + lease_noncurrent
    else:
        leases = None
        flags.append("LEASE_LIABILITIES_MISSING_OR_INCOMPLETE")

    normalized: dict[str, Any] = {}
    factor_values: dict[str, Any] = {}
    for key, value in values.items():
        if value is None:
            normalized[key] = None
            continue
        crore, factor = _normalize_to_crore(value, currency, scale)
        normalized[key] = str(crore) if crore is not None else None
        factor_values[key] = str(factor) if factor is not None else None
    for key, value in capex_components.items():
        if value is not None:
            crore, factor = _normalize_to_crore(value, currency, scale)
            normalized[key] = str(crore) if crore is not None else None
            factor_values[key] = str(factor) if factor is not None else None
    for key, value in (("total_debt", debt), ("lease_liabilities", leases), ("free_cash_flow", fcf),
                       ("free_cash_flow_after_ppe_disposals", fcf_after_disposals),
                       ("total_equity", equity), ("equity_attributable_to_owners", owners_equity),
                       ("cash", cash), ("operating_cash_flow", ocf), ("capex", capex_raw),
                       ("ppe_disposal_proceeds", ppe_disposals)):
        crore, factor = _normalize_to_crore(value, currency, scale)
        normalized[key] = str(crore) if crore is not None else None
        factor_values[key] = str(factor) if factor is not None else None

    shares = None
    capital = values.get("paid_up_share_capital")
    face_value = values.get("face_value")
    if capital is not None and face_value is not None and face_value > 0:
        # Filing monetary capital is in the filing scale; turn it into rupees
        # before dividing by face value. Shares remain approximate if capital
        # is rounded or classes/corporate actions are not independently checked.
        _, unit_factor = _normalize_to_crore(Decimal(1), currency, scale)
        if unit_factor is not None:
            shares = capital * (unit_factor * Decimal(10000000)) / face_value
    price_date, price = price_row if price_row else (None, None)
    price_decimal = Decimal(str(price)) if price is not None else None
    market_cap_crore = price_decimal * shares / Decimal(10000000) if price_decimal and shares else None
    debt_crore = Decimal(normalized["total_debt"]) if normalized.get("total_debt") is not None else None
    cash_crore = Decimal(normalized["cash"]) if normalized.get("cash") is not None else None
    lease_crore = Decimal(normalized["lease_liabilities"]) if normalized.get("lease_liabilities") is not None else None
    ev_ex_leases = market_cap_crore + debt_crore - cash_crore if all(v is not None for v in (market_cap_crore, debt_crore, cash_crore)) else None
    ev_incl_leases = ev_ex_leases + lease_crore if ev_ex_leases is not None and lease_crore is not None else None
    confidence = "HIGH" if not flags and all(values.get(k) is not None for k in ("operating_cash_flow", "total_equity", "cash")) and capex_raw is not None and debt is not None else "MEDIUM" if not any(flag.startswith("UNIT_UNKNOWN") for flag in flags) else "LOW"
    return {
        "status": "REVIEW", "extraction_confidence": confidence,
        "validation_status": "REVIEW_REQUIRED" if flags else "AVAILABLE_NOT_INDEPENDENTLY_VERIFIED",
        "quality_flags": flags, "raw_inputs": {key: str(value) if value is not None else None for key, value in values.items()},
        "normalized_inputs_crore": normalized, "conversion_factors_to_crore": factor_values,
        "fact_validation": facts, "filing_metadata": metadata,
        "capex_components_positive": {key: str(value) if value is not None else None for key, value in capex_components.items()},
        "capex_definition": capex_definition,
        "total_debt": str(debt) if debt is not None else None,
        "fcf": str(fcf) if fcf is not None else None,
        "fcf_after_ppe_disposals": str(fcf_after_disposals) if fcf_after_disposals is not None else None,
        "debt_equity": str(debt_equity) if debt_equity is not None else None,
        "equity_includes_nci": (equity is not None and owners_equity is not None and equity != owners_equity),
        "shares_approx": str(shares) if shares is not None else None,
        "shares_validation_status": "APPROXIMATE_UNVERIFIED" if shares is not None else "MISSING",
        "shares_verification_date": None,
        "price_date": price_date, "price": str(price_decimal) if price_decimal is not None else None,
        "market_cap_crore_approx": str(market_cap_crore) if market_cap_crore is not None else None,
        "market_cap_validation_status": "APPROXIMATE" if market_cap_crore is not None else "MISSING",
        "enterprise_value_excluding_leases_crore_approx": str(ev_ex_leases) if ev_ex_leases is not None else None,
        "enterprise_value_including_leases_crore_approx": str(ev_incl_leases) if ev_incl_leases is not None else None,
        "ttm": None,
        "yield_note": "Annual FCF and OCF/EV yields are produced only by the Value input inventory from validated TTM flows.",
    }


def _reparse_candidate_record(record: tuple[Any, ...]) -> tuple[str, dict[str, Any], str | None, str | None]:
    key, rows_text, currency, scale, basis, period_end = record
    extracted = json.loads(rows_text or "[]")
    if not currency or not scale:
        row_currency, row_scale = _presentation_currency_scale(extracted)
        currency = currency or row_currency
        scale = scale or row_scale
    candidate_rows = _candidate_rows_from_extracted(extracted, period_end)
    metadata = {"currency": currency, "scale": scale, "statement_basis": basis,
                "filing_period_end": _date_key(period_end),
                **_filing_row_metadata(extracted, period_end)}
    parsed = {"metadata": metadata, "candidate_rows": candidate_rows}
    return key, _candidate_metrics(parsed, None), currency, scale


def reparse_staged_candidates(database: Path = DATABASE, symbols: set[str] | None = None,
                              workers: int = 4) -> int:
    """Rebuild stored filing candidates offline with parallel CPU parsing."""
    workers = max(1, workers)
    with sqlite3.connect(database, timeout=3600) as db:
        db.execute("PRAGMA busy_timeout=300000")
        ensure_schema(db)
        query = """
            SELECT filing_key,rows_json,source_currency,source_scale,consolidation,period_end
            FROM value_rendered_filing_imports WHERE status='PARSED'
        """
        params: tuple[Any, ...] = ()
        if symbols:
            query += f" AND symbol IN ({','.join('?' for _ in symbols)})"
            params = tuple(sorted(symbol.upper() for symbol in symbols))
        cursor = db.execute(query, params)
        processed = 0
        executor = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
        try:
            while batch := cursor.fetchmany(32):
                parsed_batch = (executor.map(_reparse_candidate_record, batch, chunksize=4)
                                if executor else map(_reparse_candidate_record, batch))
                updates = []
                for key, candidates, currency, scale in parsed_batch:
                    updates.append((json.dumps(candidates, separators=(",", ":")), currency, scale, PARSER_VERSION,
                                    candidates["validation_status"], candidates["extraction_confidence"],
                                    json.dumps(candidates["quality_flags"]), key))
                for attempt in range(8):
                    try:
                        db.executemany("""UPDATE value_rendered_filing_imports
                            SET candidates_json=?,source_currency=COALESCE(source_currency,?),
                                source_scale=COALESCE(source_scale,?),parser_version=?,validation_status=?,
                                extraction_confidence=?,quality_flags_json=?
                            WHERE filing_key=?""", updates)
                        db.commit()
                        break
                    except sqlite3.OperationalError as error:
                        if "locked" not in str(error).lower() and "busy" not in str(error).lower():
                            raise
                        if attempt == 7:
                            raise
                        time.sleep(min(60, 2 ** attempt))
                processed += len(updates)
                if processed % 1000 < len(updates):
                    print(f"Offline filing reparse progress: {processed} filings.", flush=True)
        finally:
            if executor:
                executor.shutdown(wait=True, cancel_futures=True)
    return processed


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


def import_symbol_periods(*, symbol: str, period_ends: set[str],
                          database: Path = DATABASE, delay: float = 0.25) -> dict[str, Any]:
    """Stage selected historical periods for one symbol from NSE's filing feed."""
    session = requests.Session()
    universe = fetch_active_nse_symbols(session)
    item = next((row for row in universe if row["symbol"] == symbol.upper()), None)
    if not item:
        raise ValueError(f"{symbol} is not in NSE's active equity master")
    records = [row for row in fetch_filing_metadata(session)
               if str(row.get("symbol", "")).upper() == symbol.upper()
               and _date_key(row.get("qe_Date")) in period_ends]
    selected = {}
    for period in period_ends:
        matches = [r for r in records if _date_key(r.get("qe_Date")) == period]
        if not matches:
            continue
        matches.sort(key=lambda r: (
            str(r.get("consolidated", "")).casefold() == "consolidated",
            _date_key(r.get("broadcast_Date")),
        ), reverse=True)
        selected[period] = matches[0]

    output: dict[str, Any] = {"symbol": symbol.upper(), "requested_periods": sorted(period_ends),
                              "staged": [], "not_found": sorted(period_ends - set(selected)),
                              "failed": []}
    with sqlite3.connect(database, timeout=60) as db:
        ensure_schema(db)
        price = db.execute("SELECT trade_date,close FROM daily_prices WHERE symbol=? AND close IS NOT NULL "
                           "ORDER BY trade_date DESC LIMIT 1", (symbol.upper(),)).fetchone()
        for period, record in sorted(selected.items()):
            url = str(record["ixbrl"])
            key = _filing_key(symbol, url)
            try:
                response = _get(session, url)
                rows, parsed = parse_rendered_filing(response.text, period)
                if len(rows) < 10:
                    raise ValueError(f"Rendered report yielded only {len(rows)} rows")
                candidates = _candidate_metrics(parsed, price)
                db.execute("""INSERT INTO value_rendered_filing_imports(
                    filing_key,symbol,isin,company_name,filing_type,period_end,filing_date,
                    consolidation,source_url,source_sha256,source_currency,source_scale,
                    parsed_row_count,rows_json,candidates_json,status,parser_version,fetched_at,error_message,
                    validation_status,extraction_confidence,quality_flags_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PARSED',?,?,NULL,?,?,?)
                ON CONFLICT(filing_key) DO UPDATE SET
                    source_sha256=excluded.source_sha256,source_currency=excluded.source_currency,
                    source_scale=excluded.source_scale,parsed_row_count=excluded.parsed_row_count,
                    rows_json=excluded.rows_json,candidates_json=excluded.candidates_json,
                    status='PARSED',parser_version=excluded.parser_version,
                    fetched_at=excluded.fetched_at,error_message=NULL,
                    validation_status=excluded.validation_status,
                    extraction_confidence=excluded.extraction_confidence,
                    quality_flags_json=excluded.quality_flags_json""", (
                    key, symbol.upper(), item.get("isin"), item.get("company_name") or record.get("cmName"),
                    record.get("type") or "Integrated Filing- Financials", period,
                    _date_key(record.get("broadcast_Date")), record.get("consolidated"), url,
                    hashlib.sha256(response.content).hexdigest(), parsed["metadata"].get("currency"),
                    parsed["metadata"].get("scale"), len(rows),
                    json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(candidates, ensure_ascii=False, separators=(",", ":")),
                    PARSER_VERSION, utc_now(), candidates["validation_status"],
                    candidates["extraction_confidence"], json.dumps(candidates["quality_flags"]),
                ))
                output["staged"].append({"period_end": period,
                                         "filing_date": _date_key(record.get("broadcast_Date")),
                                         "basis": record.get("consolidated"), "scale": parsed["metadata"].get("scale")})
            except Exception as error:
                output["failed"].append({"period_end": period, "error": f"{type(error).__name__}: {error}"})
            db.commit()
            if delay:
                time.sleep(delay)
    return output


def _stage_historical_record(db: sqlite3.Connection, session: requests.Session,
                            symbol: str, item: dict[str, str], record: dict[str, Any],
                            price_row: tuple[str, float] | None) -> None:
    period_end = _date_key(record.get("qe_Date"))
    url = str(record["ixbrl"])
    response = _get(session, url)
    rows, parsed = parse_rendered_filing(response.text, period_end)
    if len(rows) < 10:
        raise ValueError(f"Rendered report yielded only {len(rows)} rows")
    candidates = _candidate_metrics(parsed, price_row)
    db.execute("""INSERT INTO value_rendered_filing_imports(
        filing_key,symbol,isin,company_name,filing_type,period_end,filing_date,
        consolidation,source_url,source_sha256,source_currency,source_scale,
        parsed_row_count,rows_json,candidates_json,status,parser_version,fetched_at,error_message,
        validation_status,extraction_confidence,quality_flags_json
    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PARSED',?,?,NULL,?,?,?)
    ON CONFLICT(filing_key) DO UPDATE SET
        source_sha256=excluded.source_sha256,source_currency=excluded.source_currency,
        source_scale=excluded.source_scale,parsed_row_count=excluded.parsed_row_count,
        rows_json=excluded.rows_json,candidates_json=excluded.candidates_json,
        status='PARSED',parser_version=excluded.parser_version,fetched_at=excluded.fetched_at,
        error_message=NULL,validation_status=excluded.validation_status,
        extraction_confidence=excluded.extraction_confidence,
        quality_flags_json=excluded.quality_flags_json""", (
        _filing_key(symbol, url), symbol, item.get("isin"),
        item.get("company_name") or record.get("cmName"),
        record.get("type") or "Integrated Filing- Financials", period_end,
        _date_key(record.get("broadcast_Date")), record.get("consolidated"), url,
        hashlib.sha256(response.content).hexdigest(), parsed["metadata"].get("currency"),
        parsed["metadata"].get("scale"), len(rows),
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
        json.dumps(candidates, ensure_ascii=False, separators=(",", ":")),
        PARSER_VERSION, utc_now(), candidates["validation_status"],
        candidates["extraction_confidence"], json.dumps(candidates["quality_flags"]),
    ))


def import_all(*, database: Path = DATABASE, limit: int | None = None,
               delay: float = 0.25, force: bool = False,
               progress_every: int = 25, history_limit: int = 0,
               only_symbols: set[str] | None = None) -> dict[str, int]:
    """Refresh latest filings and optionally backfill missing TTM source periods."""
    session = requests.Session()
    print("Population: fetching active NSE equity symbols...", flush=True)
    symbols = fetch_active_nse_symbols(session)
    if only_symbols is not None:
        symbols = [item for item in symbols if item["symbol"] in only_symbols]
    if limit is not None:
        symbols = symbols[:max(0, limit)]
    symbol_map = {item["symbol"]: item for item in symbols}
    print(f"Population: {len(symbol_map)} active symbols; fetching filing metadata...", flush=True)
    records = fetch_filing_metadata(session)
    latest = select_latest_filings(records, set(symbol_map))
    print(f"Population: received {len(records)} filing records; {len(latest)} latest filings to process.",
          flush=True)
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
        # NSE's equity master has no sector field. Preserve the existing local
        # classifications so filing population does not clear Value peer data.
        db.execute("""
            UPDATE value_stock_universe
            SET sector=(SELECT sc.sector FROM stock_classifications sc
                        WHERE sc.symbol=value_stock_universe.symbol)
            WHERE (sector IS NULL OR TRIM(sector)='')
              AND EXISTS (SELECT 1 FROM stock_classifications sc
                          WHERE sc.symbol=value_stock_universe.symbol
                            AND sc.sector IS NOT NULL AND TRIM(sc.sector)<>'')
        """)
        db.commit()

        inserted = skipped = failed = no_filing = 0
        prices = {row[0]: (row[1], row[2]) for row in db.execute("""
            SELECT p.symbol,p.trade_date,p.close FROM daily_prices p
            JOIN (SELECT symbol,MAX(trade_date) AS d FROM daily_prices WHERE close IS NOT NULL GROUP BY symbol) x
              ON x.symbol=p.symbol AND x.d=p.trade_date WHERE p.close IS NOT NULL
        """)}
        seen_symbols: set[str] = set()
        for index, (_, record) in enumerate(sorted(latest.items()), start=1):
            symbol = str(record.get("symbol") or "").strip().upper()
            if symbol not in symbol_map:
                continue
            seen_symbols.add(symbol)
            item = symbol_map[symbol]
            url = str(record["ixbrl"])
            key = _filing_key(symbol, url)
            old = db.execute("SELECT status,parser_version FROM value_rendered_filing_imports WHERE filing_key=?", (key,)).fetchone()
            if old and old[0] == "PARSED" and old[1] == PARSER_VERSION and not force:
                skipped += 1
                continue
            try:
                response = _get(session, url)
                period_end = _date_key(record.get("qe_Date"))
                rows, parsed = parse_rendered_filing(response.text, period_end)
                if len(rows) < 10:
                    raise ValueError(f"Rendered report yielded only {len(rows)} table rows")
                price_row = prices.get(symbol)
                candidates = _candidate_metrics(parsed, price_row)
                digest = hashlib.sha256(response.content).hexdigest()
                filing_date = _date_key(record.get("broadcast_Date"))
                db.execute("""
                    INSERT INTO value_rendered_filing_imports(
                        filing_key,symbol,isin,company_name,filing_type,period_end,filing_date,
                        consolidation,source_url,source_sha256,source_currency,source_scale,
                        parsed_row_count,rows_json,candidates_json,status,parser_version,fetched_at,error_message,
                        validation_status,extraction_confidence,quality_flags_json
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PARSED',?,?,NULL,?,?,?)
                    ON CONFLICT(filing_key) DO UPDATE SET
                        isin=excluded.isin,company_name=excluded.company_name,period_end=excluded.period_end,
                        filing_date=excluded.filing_date,consolidation=excluded.consolidation,
                        source_sha256=excluded.source_sha256,source_currency=excluded.source_currency,
                        source_scale=excluded.source_scale,parsed_row_count=excluded.parsed_row_count,
                        rows_json=excluded.rows_json,candidates_json=excluded.candidates_json,
                        status='PARSED',parser_version=excluded.parser_version,fetched_at=excluded.fetched_at,
                        error_message=NULL,validation_status=excluded.validation_status,
                        extraction_confidence=excluded.extraction_confidence,
                        quality_flags_json=excluded.quality_flags_json
                """, (
                    key, symbol, item.get("isin"), item.get("company_name") or record.get("cmName"),
                    record.get("type") or "Integrated Filing- Financials", period_end, filing_date,
                    record.get("consolidated"), url, digest, parsed["metadata"].get("currency"),
                    parsed["metadata"].get("scale"), len(rows),
                    json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(candidates, ensure_ascii=False, separators=(",", ":")),
                    PARSER_VERSION, utc_now(), candidates["validation_status"],
                    candidates["extraction_confidence"], json.dumps(candidates["quality_flags"]),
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
        no_filing = len(set(symbol_map) - seen_symbols)
        history_staged = history_failed = 0
        if history_limit > 0:
            # TTM needs the FY and matching prior-year YTD filings. Annual
            # earnings growth also needs the two latest audited FY filings.
            # Backfill the union of those source periods in bounded batches.
            candidates_by_period: dict[tuple[str, str, str], dict[str, Any]] = {}
            for record in records:
                symbol = str(record.get("symbol") or "").strip().upper()
                period = _date_key(record.get("qe_Date"))
                basis = str(record.get("consolidated") or "").strip().casefold()
                if symbol not in symbol_map or not period or basis not in {"consolidated", "standalone"}:
                    continue
                key = (symbol, period, basis)
                previous = candidates_by_period.get(key)
                if previous is None or _date_key(record.get("broadcast_Date")) >= _date_key(previous.get("broadcast_Date")):
                    candidates_by_period[key] = record

            history_jobs: list[tuple[str, str, dict[str, str], dict[str, Any]]] = []
            for latest_record in latest.values():
                symbol = str(latest_record.get("symbol") or "").strip().upper()
                basis = str(latest_record.get("consolidated") or "").strip().casefold()
                current_period = _date_key(latest_record.get("qe_Date"))
                if symbol not in symbol_map or not current_period or basis not in {"consolidated", "standalone"}:
                    continue
                end = datetime.strptime(current_period, "%Y-%m-%d").date()
                fy_year = end.year if end.month >= 4 else end.year - 1
                required_periods = {
                    datetime(fy_year, 3, 31).date().isoformat(),
                    datetime(fy_year - 1, 3, 31).date().isoformat(),
                }
                if end.month in {6, 9, 12}:
                    required_periods.add(datetime(end.year - 1, end.month, end.day).date().isoformat())
                for period in sorted(required_periods):
                    existing = db.execute("""SELECT status,parser_version FROM value_rendered_filing_imports
                        WHERE symbol=? AND period_end=? AND lower(consolidation)=?
                        ORDER BY filing_date DESC LIMIT 1""", (symbol, period, basis)).fetchone()
                    if existing and existing[0] == "PARSED" and existing[1] == PARSER_VERSION:
                        continue
                    historical = candidates_by_period.get((symbol, period, basis))
                    if historical:
                        history_jobs.append((symbol, period, symbol_map[symbol], historical))
            history_jobs.sort(key=lambda job: (job[0], job[1]))
            for index, (symbol, period, item, historical) in enumerate(history_jobs[:history_limit], start=1):
                try:
                    _stage_historical_record(db, session, symbol, item, historical, prices.get(symbol))
                    history_staged += 1
                except Exception as error:
                    history_failed += 1
                    key = _filing_key(symbol, str(historical.get("ixbrl") or ""))
                    db.execute("""INSERT INTO value_rendered_filing_imports(
                        filing_key,symbol,isin,company_name,filing_type,period_end,filing_date,
                        consolidation,source_url,status,parser_version,fetched_at,error_message
                    ) VALUES(?,?,?,?,?,?,?,?,?,'FETCH_FAILED',?,?,?)
                    ON CONFLICT(filing_key) DO UPDATE SET
                        status=CASE WHEN value_rendered_filing_imports.status='PARSED'
                                    THEN 'PARSED' ELSE 'FETCH_FAILED' END,
                        fetched_at=excluded.fetched_at,error_message=excluded.error_message""",
                        (key, symbol, item.get("isin"), item.get("company_name") or historical.get("cmName"),
                         historical.get("type") or "Integrated Filing- Financials", period,
                         _date_key(historical.get("broadcast_Date")), historical.get("consolidated"),
                         str(historical.get("ixbrl") or ""), PARSER_VERSION, utc_now(),
                         f"{type(error).__name__}: {error}"[:1000]))
                db.commit()
                if index % max(1, progress_every) == 0:
                    print(f"Historical backfill {index}/{min(len(history_jobs), history_limit)}: "
                          f"parsed={history_staged}, failed={history_failed}", flush=True)
                if delay:
                    time.sleep(delay)
        db.commit()
    return {"universe": len(symbol_map), "filings_available": len(latest), "parsed": inserted,
            "skipped": skipped, "failed": failed, "no_filing": no_filing,
            "history_staged": history_staged, "history_failed": history_failed}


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
    parser.add_argument("--workers", type=int, default=4,
                        help="Local worker processes for --reparse-staged (default: 4)")
    parser.add_argument("--symbol", action="append", default=[],
                        help="Limit latest filing import or --reparse-staged to this symbol; repeat as needed")
    parser.add_argument("--history-symbol", help="Stage selected historical filing periods for one symbol")
    parser.add_argument("--period-end", action="append", default=[],
                        help="Historical period end (YYYY-MM-DD); repeat for multiple periods")
    parser.add_argument("--progress-every", type=int, default=25)
    parser.add_argument("--history-limit", type=int, default=0,
                        help="Maximum missing FY/prior-YTD filings to backfill in this run")
    args = parser.parse_args()
    if args.reparse_staged:
        count = reparse_staged_candidates(args.database, set(args.symbol) or None, args.workers)
        print(f"Reparsed {count} staged filings from stored rows with {max(1, args.workers)} worker(s); "
              "no NSE downloads or score writes.")
        return
    if args.history_symbol:
        if not args.period_end:
            parser.error("--history-symbol requires at least one --period-end")
        result = import_symbol_periods(symbol=args.history_symbol,
                                       period_ends=set(args.period_end), database=args.database,
                                       delay=args.delay)
        print("NSE historical filing import:", json.dumps(result, ensure_ascii=False))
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
                         progress_every=args.progress_every, history_limit=args.history_limit,
                         only_symbols=target if target is not None else (set(args.symbol) or None))
    print("NSE rendered filing import:", json.dumps(summary, ensure_ascii=False))
    print("All parsed values are in REVIEW staging; no accepted financials, ranks, or Momentum rows were changed.")


if __name__ == "__main__":
    main()
