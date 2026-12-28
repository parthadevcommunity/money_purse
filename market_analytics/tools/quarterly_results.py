"""Fetch NSE quarterly results into one table for goal checks.

The table ``quarterly_results`` has one row per symbol and quarter end, in
INR crore. It lets an LLM compare what management said in a concall with the
numbers the company later reported.

Sources (both public NSE feeds, XBRL files):

1. NSE Integrated Filing feed (quarter ends from 2025-03-31 onward).
2. NSE Financial Results feed (older quarters, for example 2024-12-31).

Consolidated results are preferred. Standalone results are used only when no
Consolidated filing exists for that quarter. A missing value stays NULL and
the reason is recorded in ``raw_json.missing``. A failed fetch is stored as a
row with ``fetch_status='error'`` and ``fetch_error``.

Dry run is the default. Add ``--apply`` to write rows.

    python3 -m market_analytics.tools.quarterly_results run --symbols TCS RELIANCE INFY --quarters 8
    python3 -m market_analytics.tools.quarterly_results run --symbols TCS --quarters 8 --apply
    python3 -m market_analytics.tools.quarterly_results show --symbol TCS
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import requests

from market_analytics import PROJECT_ROOT
from market_analytics.tools.concalls import last_quarter_ends, quarter_label

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"

NSE_BASE = "https://www.nseindia.com"
INTEGRATED_API = NSE_BASE + "/api/integrated-filing-results"
RESULTS_API = NSE_BASE + "/api/corporates-financial-results"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_BASE + "/companies-listing/corporate-filings-financial-results",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS quarterly_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    quarter_end TEXT NOT NULL,
    quarter TEXT,
    fy TEXT,
    statement_basis TEXT NOT NULL,
    audit_status TEXT,
    filing_date TEXT,
    revenue_cr REAL,
    other_income_cr REAL,
    total_expenses_cr REAL,
    finance_cost_cr REAL,
    depreciation_cr REAL,
    pbt_cr REAL,
    tax_expense_cr REAL,
    pat_cr REAL,
    pat_owners_cr REAL,
    ebitda_cr REAL,
    ebitda_margin_pct REAL,
    eps_basic REAL,
    total_debt_cr REAL,
    cash_cr REAL,
    equity_cr REAL,
    ocf_ytd_cr REAL,
    capex_ytd_cr REAL,
    ytd_start TEXT,
    source TEXT NOT NULL,
    source_url TEXT,
    fetch_status TEXT NOT NULL,
    fetch_error TEXT,
    fetched_at TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    UNIQUE(symbol, quarter_end)
);
CREATE INDEX IF NOT EXISTS idx_quarterly_results_symbol_quarter
    ON quarterly_results(symbol, quarter_end);
"""

# XBRL tag candidates, in priority order. Values are in INR (converted to
# crore) unless noted. Quarter facts use the 3-month context; YTD facts use the
# year-to-date context; balance sheet facts use the instant context.
QUARTER_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": ("RevenueFromOperations",),
    "other_income": ("OtherIncome",),
    "total_expenses": ("Expenses", "TotalExpenses"),
    "finance_cost": ("FinanceCosts", "SegmentFinanceCosts"),
    "depreciation": (
        "DepreciationDepletionAndAmortisationExpense",
        "DepreciationAndAmortisationExpense",
    ),
    "pbt": ("ProfitBeforeTax", "ProfitBeforeExceptionalItemsAndTax"),
    "tax_expense": ("TaxExpense",),
    "pat": ("ProfitLossForPeriod", "ProfitLossForPeriodFromContinuingOperations"),
    "pat_owners": ("ProfitOrLossAttributableToOwnersOfParent",),
    "eps_basic": (
        "BasicEarningsLossPerShareFromContinuingOperations",
        "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
    ),
}
YTD_TAGS: dict[str, tuple[str, ...]] = {
    "ocf_ytd": ("CashFlowsFromUsedInOperatingActivities",),
}
CAPEX_PPE_TAGS = (
    "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
)
CAPEX_INTANGIBLE_TAGS = (
    "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",
)
INSTANT_TAGS: dict[str, tuple[str, ...]] = {
    "debt_current": ("BorrowingsCurrent",),
    "debt_noncurrent": ("BorrowingsNoncurrent",),
    "cash": ("CashAndCashEquivalents",),
    "equity": ("Equity", "TotalEquity", "EquityAttributableToOwnersOfParent"),
}
EBITDA_DEFINITION = "pbt + finance_cost + depreciation - other_income"
CRORE_DIVISOR = 10_000_000.0  # XBRL amounts are in rupees


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local(tag: str) -> str:
    return tag.split("}")[-1]


def _iso_date(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip().split(" ")[0]
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _session(timeout: float = 40) -> requests.Session:
    session = requests.Session()
    try:
        session.get(NSE_BASE, headers=HEADERS, timeout=timeout)
    except requests.RequestException:
        pass
    return session


def _get_json(session: requests.Session, url: str, params: dict[str, Any],
              timeout: float = 40) -> Any:
    response = session.get(url, params=params, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _basis(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if text == "consolidated":
        return "Consolidated"
    if text in ("standalone", "non-consolidated", "non consolidated"):
        return "Standalone"
    return None


def _integrated_records(session: requests.Session, symbol: str,
                        timeout: float = 40) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    page, size = 1, 100
    while True:
        payload = _get_json(
            session,
            INTEGRATED_API,
            {
                "index": "equities",
                "symbol": symbol.upper(),
                "period_ended": "all",
                "type": "Integrated Filing- Financials",
                "page": page,
                "size": size,
            },
            timeout=timeout,
        )
        batch = payload.get("data") if isinstance(payload, dict) else payload
        batch = batch or []
        for item in batch:
            quarter_end = _iso_date(item.get("qe_Date"))
            url = str(item.get("xbrl") or "").strip()
            basis = _basis(item.get("consolidated"))
            if not quarter_end or not url or not basis:
                continue
            records.append({
                "quarter_end": quarter_end,
                "basis": basis,
                "filing_date": _iso_date(item.get("broadcast_Date")),
                "audit_status": item.get("audited"),
                "url": url,
                "source": "nse_integrated_xbrl",
            })
        if len(batch) < size:
            break
        page += 1
        time.sleep(0.2)
    return records


def _result_records(session: requests.Session, symbol: str,
                    timeout: float = 40) -> list[dict[str, Any]]:
    payload = _get_json(
        session,
        RESULTS_API,
        {"index": "equities", "symbol": symbol.upper(), "period": "Quarterly"},
        timeout=timeout,
    )
    records: list[dict[str, Any]] = []
    for item in payload or []:
        if str(item.get("cumulative") or "").strip().lower() != "non-cumulative":
            continue
        quarter_end = _iso_date(item.get("toDate"))
        url = str(item.get("xbrl") or "").strip()
        basis = _basis(item.get("consolidated"))
        if not quarter_end or not url or not basis:
            continue
        records.append({
            "quarter_end": quarter_end,
            "basis": basis,
            "filing_date": _iso_date(item.get("filingDate")),
            "audit_status": item.get("audited"),
            "url": url,
            "source": "nse_results_xbrl",
        })
    return records


def _select_filings(records: list[dict[str, Any]], targets: list[str]
                    ) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    """Choose one filing per target quarter: Consolidated, else Standalone."""
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        if record["quarter_end"] not in targets:
            continue
        key = (record["quarter_end"], record["basis"])
        current = latest.get(key)
        if current is None or (record.get("filing_date") or "") >= (current.get("filing_date") or ""):
            latest[key] = record
    chosen: dict[str, dict[str, Any]] = {}
    bases: dict[str, list[str]] = {}
    for quarter_end in targets:
        available = [basis for (q, basis) in latest if q == quarter_end]
        bases[quarter_end] = sorted(available)
        if "Consolidated" in available:
            chosen[quarter_end] = latest[(quarter_end, "Consolidated")]
        elif "Standalone" in available:
            chosen[quarter_end] = latest[(quarter_end, "Standalone")]
    return chosen, bases


def _download_xbrl(session: requests.Session, url: str, timeout: float = 60,
                   attempts: int = 3) -> bytes:
    last_error: Exception | None = None
    headers = {**HEADERS, "Referer": NSE_BASE + "/"}
    for attempt in range(attempts):
        try:
            response = session.get(url, headers=headers, timeout=timeout)
            response.raise_for_status()
            if not response.content:
                raise ValueError("empty XBRL response")
            return response.content
        except Exception as error:  # noqa: BLE001 - retry any transport or HTTP error
            last_error = error
            time.sleep(1.5 * (attempt + 1))
    assert last_error is not None
    raise last_error


def parse_xbrl(payload: bytes, quarter_end: str) -> dict[str, Any]:
    """Parse an NSE results XBRL file and classify contexts by quarter."""
    root = ET.fromstring(payload)
    contexts: dict[str, dict[str, str | None]] = {}
    for element in root:
        if _local(element.tag) != "context":
            continue
        context_id = element.attrib.get("id")
        if not context_id:
            continue
        start = end = None
        for child in element.iter():
            name = _local(child.tag)
            if name == "startDate":
                start = (child.text or "").strip() or None
            elif name == "endDate":
                end = (child.text or "").strip() or None
        contexts[context_id] = {"start": start, "end": end}

    target = date.fromisoformat(quarter_end)
    kinds: dict[str, str] = {}
    for context_id, context in contexts.items():
        start, end = context.get("start"), context.get("end")
        if end:
            try:
                end_date = date.fromisoformat(end[:10])
            except ValueError:
                end_date = None
            if end_date != target:
                kinds[context_id] = "other"
                continue
            if not start:
                kinds[context_id] = "instant"
                continue
            try:
                days = (end_date - date.fromisoformat(start[:10])).days
            except ValueError:
                kinds[context_id] = "other"
                continue
            if 80 <= days <= 100:
                kinds[context_id] = "quarter"
            elif days > 100:
                kinds[context_id] = "ytd"
            else:
                kinds[context_id] = "other"
        elif not start:
            kinds[context_id] = "instant"
        else:
            kinds[context_id] = "other"

    facts: list[dict[str, str | None]] = []
    for element in root:
        context_id = element.attrib.get("contextRef")
        if not context_id:
            continue
        facts.append({
            "tag": _local(element.tag),
            "context": context_id,
            "value": (element.text or "").strip(),
            "unit": element.attrib.get("unitRef"),
        })
    return {"contexts": contexts, "kinds": kinds, "facts": facts}


def _pick_value(parsed: dict[str, Any], tags: tuple[str, ...], kind: str,
                preferred_context: str) -> tuple[float | None, dict[str, Any]]:
    """Return one numeric value for a tag list and context kind."""
    kinds = parsed["kinds"]
    for tag in tags:
        matches = [
            fact for fact in parsed["facts"]
            if fact["tag"] == tag and kinds.get(fact["context"] or "") == kind
        ]
        if not matches:
            continue
        numeric: list[tuple[float, dict[str, Any]]] = []
        for fact in matches:
            text = (fact["value"] or "").replace(",", "").strip()
            if not text or text.lower() in {"-", "—", "na", "n/a"}:
                continue
            try:
                numeric.append((float(text), fact))
            except ValueError:
                continue
        if not numeric:
            continue
        preferred = [item for item in numeric if item[1]["context"] == preferred_context]
        if preferred:
            numeric = preferred
        distinct = sorted({value for value, _ in numeric})
        if len(distinct) > 1:
            return None, {
                "status": "AMBIGUOUS",
                "tag": tag,
                "candidates": distinct,
                "contexts": sorted({str(item[1]["context"]) for item in numeric}),
            }
        value, fact = numeric[0]
        return value, {
            "status": "AVAILABLE",
            "tag": tag,
            "context": fact["context"],
            "raw_value": fact["value"],
            "unit": fact["unit"],
        }
    return None, {"status": "MISSING", "tags_checked": list(tags)}


def _missing_reason(meta: dict[str, Any]) -> str:
    status = meta.get("status")
    if status == "MISSING":
        return "not found in XBRL: " + ", ".join(meta.get("tags_checked", []))
    if status == "AMBIGUOUS":
        return "ambiguous value in XBRL: " + ", ".join(str(v) for v in meta.get("candidates", []))
    return str(meta.get("reason") or status)


def _crore(value: float | None, meta: dict[str, Any]) -> float | None:
    if value is None:
        return None
    unit = (meta.get("unit") or "").upper()
    if unit and unit != "INR":
        meta["status"] = "NON_INR_UNIT"
        meta["reason"] = f"unit is {unit}, not INR"
        return None
    return round(value / CRORE_DIVISOR, 2)


def _build_row(symbol: str, quarter_end: str, filing: dict[str, Any] | None,
               available_bases: list[str], session: requests.Session,
               fetched_at: str) -> dict[str, Any]:
    quarter, fy = quarter_label(date.fromisoformat(quarter_end))
    row: dict[str, Any] = {
        "symbol": symbol.upper(),
        "quarter_end": quarter_end,
        "quarter": quarter,
        "fy": fy,
        "statement_basis": filing["basis"] if filing else "none",
        "audit_status": filing.get("audit_status") if filing else None,
        "filing_date": filing.get("filing_date") if filing else None,
        "revenue_cr": None,
        "other_income_cr": None,
        "total_expenses_cr": None,
        "finance_cost_cr": None,
        "depreciation_cr": None,
        "pbt_cr": None,
        "tax_expense_cr": None,
        "pat_cr": None,
        "pat_owners_cr": None,
        "ebitda_cr": None,
        "ebitda_margin_pct": None,
        "eps_basic": None,
        "total_debt_cr": None,
        "cash_cr": None,
        "equity_cr": None,
        "ocf_ytd_cr": None,
        "capex_ytd_cr": None,
        "ytd_start": None,
        "source": filing["source"] if filing else "none",
        "source_url": filing.get("url") if filing else None,
        "fetch_status": "ok",
        "fetch_error": None,
        "fetched_at": fetched_at,
        "raw_json": "",
    }
    raw: dict[str, Any] = {
        "available_bases": available_bases,
        "ebitda_definition": EBITDA_DEFINITION,
        "tags": {},
        "missing": {},
    }
    if filing is None:
        row["fetch_status"] = "error"
        row["fetch_error"] = "no NSE quarterly result filing found in the feeds"
        raw["missing"]["all"] = row["fetch_error"]
        row["raw_json"] = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
        return row

    try:
        payload = _download_xbrl(session, filing["url"])
        parsed = parse_xbrl(payload, quarter_end)
    except Exception as error:  # noqa: BLE001 - a failed fetch is stored as data
        row["fetch_status"] = "error"
        row["fetch_error"] = f"{type(error).__name__}: {error}"
        raw["missing"]["all"] = row["fetch_error"]
        row["raw_json"] = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
        return row

    tags_meta: dict[str, Any] = raw["tags"]
    missing: dict[str, Any] = raw["missing"]

    for field, tags in QUARTER_TAGS.items():
        value, meta = _pick_value(parsed, tags, "quarter", "OneD")
        if field == "eps_basic":
            if value is not None:
                row[field] = round(value, 2)
            else:
                missing[field] = _missing_reason(meta)
            tags_meta[field] = meta
            continue
        converted = _crore(value, meta)
        if converted is not None:
            row[f"{field}_cr"] = converted
        else:
            missing[f"{field}_cr"] = _missing_reason(meta)
        tags_meta[field] = meta

    for field, tags in YTD_TAGS.items():
        value, meta = _pick_value(parsed, tags, "ytd", "FourD")
        converted = _crore(value, meta)
        if converted is not None:
            row[f"{field}_cr"] = converted
        else:
            missing[f"{field}_cr"] = _missing_reason(meta)
        tags_meta[field] = meta

    ppe_value, ppe_meta = _pick_value(parsed, CAPEX_PPE_TAGS, "ytd", "FourD")
    intangible_value, intangible_meta = _pick_value(
        parsed, CAPEX_INTANGIBLE_TAGS, "ytd", "FourD")
    ppe = _crore(ppe_value, ppe_meta)
    intangible = _crore(intangible_value, intangible_meta)
    tags_meta["capex_ppe"] = ppe_meta
    tags_meta["capex_intangible"] = intangible_meta
    if ppe is not None and intangible is not None:
        row["capex_ytd_cr"] = round(ppe + intangible, 2)
        raw["capex_components"] = {"ppe_cr": ppe, "intangible_cr": intangible}
    else:
        missing["capex_ytd_cr"] = "capex ppe or intangible tag missing"
    for context_id, kind in parsed["kinds"].items():
        if kind == "ytd":
            raw["ytd_start"] = parsed["contexts"][context_id].get("start")
            break

    instant_values: dict[str, float | None] = {}
    for field, tags in INSTANT_TAGS.items():
        value, meta = _pick_value(parsed, tags, "instant", "OneI")
        converted = _crore(value, meta)
        instant_values[field] = converted
        tags_meta[field] = meta
        if converted is None:
            missing[field] = _missing_reason(meta)
    if all(value is None for value in instant_values.values()):
        raw["balance_sheet_note"] = (
            "no balance sheet or cash flow tags found in this filing; "
            "Q1 and Q3 quarterly result filings often carry only the P&L"
        )
    row["cash_cr"] = instant_values.get("cash")
    row["equity_cr"] = instant_values.get("equity")

    debt_parts = [instant_values.get("debt_current"), instant_values.get("debt_noncurrent")]
    if all(part is not None for part in debt_parts):
        row["total_debt_cr"] = round(sum(part for part in debt_parts if part is not None), 2)
    else:
        missing["total_debt_cr"] = "borrowings current or non-current tag missing"

    required = ("pbt_cr", "finance_cost_cr", "depreciation_cr", "other_income_cr", "revenue_cr")
    if all(row[field] is not None for field in required):
        ebitda = row["pbt_cr"] + row["finance_cost_cr"] + row["depreciation_cr"] - row["other_income_cr"]
        row["ebitda_cr"] = round(ebitda, 2)
        if row["revenue_cr"]:
            row["ebitda_margin_pct"] = round(ebitda / row["revenue_cr"] * 100, 2)
    else:
        missing["ebitda_cr"] = "needs " + ", ".join(
            field for field in required if row[field] is None
        )
    row["ytd_start"] = raw.get("ytd_start")

    row["raw_json"] = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    return row


def _upsert(db: sqlite3.Connection, rows: list[dict[str, Any]]) -> int:
    columns = [
        "symbol", "quarter_end", "quarter", "fy", "statement_basis",
        "audit_status", "filing_date", "revenue_cr", "other_income_cr",
        "total_expenses_cr", "finance_cost_cr", "depreciation_cr", "pbt_cr",
        "tax_expense_cr", "pat_cr", "pat_owners_cr", "ebitda_cr",
        "ebitda_margin_pct", "eps_basic", "total_debt_cr", "cash_cr",
        "equity_cr", "ocf_ytd_cr", "capex_ytd_cr", "ytd_start", "source",
        "source_url", "fetch_status", "fetch_error", "fetched_at", "raw_json",
    ]
    updates = ", ".join(f"{name}=excluded.{name}" for name in columns if name not in ("symbol", "quarter_end"))
    sql = (
        f"INSERT INTO quarterly_results ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)}) "
        f"ON CONFLICT(symbol, quarter_end) DO UPDATE SET {updates}"
    )
    for row in rows:
        db.execute(sql, [row[name] for name in columns])
    db.commit()
    return len(rows)


def fetch_symbol(symbol: str, targets: list[str], session: requests.Session,
                 delay: float = 0.25) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    records: list[dict[str, Any]] = []
    notes: list[str] = []
    try:
        records.extend(_integrated_records(session, symbol))
    except Exception as error:  # noqa: BLE001
        notes.append(f"integrated feed error: {type(error).__name__}: {error}")
    try:
        records.extend(_result_records(session, symbol))
    except Exception as error:  # noqa: BLE001
        notes.append(f"results feed error: {type(error).__name__}: {error}")
    chosen, bases = _select_filings(records, targets)
    fetched_at = _now_utc()
    rows = []
    for quarter_end in targets:
        row = _build_row(symbol, quarter_end, chosen.get(quarter_end),
                         bases.get(quarter_end, []), session, fetched_at)
        rows.append(row)
        if delay:
            time.sleep(delay)
    return rows, {"notes": notes, "records": len(records)}


def cmd_run(args: argparse.Namespace) -> int:
    targets = [d.isoformat() for d in last_quarter_ends(args.quarters)]
    print(f"Target quarters: {targets[0]} to {targets[-1]} ({len(targets)})")
    session = _session()
    all_rows: list[dict[str, Any]] = []
    for symbol in args.symbols:
        rows, info = fetch_symbol(symbol.upper(), targets, session)
        ok = sum(1 for row in rows if row["fetch_status"] == "ok")
        print(f"{symbol.upper()}: {ok}/{len(rows)} ok, {info['records']} feed records")
        for note in info["notes"]:
            print(f"  note: {note}")
        for row in rows:
            if row["fetch_status"] != "ok":
                print(f"  {row['quarter_end']}: {row['fetch_error']}")
        all_rows.extend(rows)

    if args.apply:
        with sqlite3.connect(args.database, timeout=60) as db:
            ensure_schema(db)
            _upsert(db, all_rows)
        print(f"Wrote {len(all_rows)} rows to quarterly_results")
    else:
        print("Dry run. Add --apply to write rows.")
        for row in all_rows[:args.limit]:
            print(
                f"  {row['symbol']} {row['quarter_end']} {row['statement_basis']}: "
                f"rev={row['revenue_cr']} ebitda={row['ebitda_cr']} "
                f"margin={row['ebitda_margin_pct']} pat={row['pat_cr']}"
            )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    rows = db.execute(
        """SELECT quarter_end, quarter, fy, statement_basis, revenue_cr,
                  ebitda_cr, ebitda_margin_pct, pat_cr, total_debt_cr,
                  ocf_ytd_cr, capex_ytd_cr, fetch_status, fetch_error
           FROM quarterly_results WHERE symbol=?
           ORDER BY quarter_end DESC LIMIT ?""",
        (args.symbol.upper(), args.limit),
    ).fetchall()
    if not rows:
        print("No rows. Run with --apply first.")
        return 1
    for row in rows:
        if row["fetch_status"] != "ok":
            print(f"{row['quarter_end']} ERROR {row['fetch_error']}")
            continue
        print(
            f"{row['quarter_end']} {row['quarter']} {row['fy']} ({row['statement_basis']}): "
            f"revenue={row['revenue_cr']} cr, ebitda={row['ebitda_cr']} cr "
            f"({row['ebitda_margin_pct']}%), pat={row['pat_cr']} cr, "
            f"debt={row['total_debt_cr']} cr, ocf_ytd={row['ocf_ytd_cr']} cr, "
            f"capex_ytd={row['capex_ytd_cr']} cr"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=str(DEFAULT_DATABASE))
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="fetch and build quarterly results")
    run.add_argument("--symbols", nargs="+", required=True)
    run.add_argument("--quarters", type=int, default=8)
    run.add_argument("--apply", action="store_true")
    run.add_argument("--limit", type=int, default=20)
    run.set_defaults(func=cmd_run)

    show = sub.add_parser("show", help="print saved rows for a symbol")
    show.add_argument("--symbol", required=True)
    show.add_argument("--limit", type=int, default=12)
    show.set_defaults(func=cmd_show)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
