"""Fill ``value_financials`` from *every* parsed NSE rendered filing.

The sibling ``publish_value_financials.py`` fills one row per symbol from the
current inventory. This script fills one row per symbol and per filing period,
so older filings are readable as columns too. It reuses the normalizers in
``input_inventory`` so the values match the inventory shape.

Money is in INR crore. A missing value stays ``NULL`` with a reason in
``raw_json.missing``. A filing is skipped when it has no source URL, no period
end or filing date, or a sector cannot be found.

Run without ``--apply`` for a dry run. A re-run updates the same rows.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT
from market_analytics.financial_metrics import average_equity
from market_analytics.value.input_inventory import (
    _annual_net_income_history,
    _normalized_financials,
    _nse_balance_facts_for_period,
    _same_period_share_count,
    _ttm_cash_flows,
    _ttm_income_statement,
)
import market_analytics.value.publish_value_financials as pvf

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"


def _filing_rows(db: sqlite3.Connection, symbols: set[str] | None = None) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    sql = """
        SELECT f.filing_key, f.symbol, f.period_end, f.filing_date, f.consolidation,
               f.source_currency, f.source_scale, f.source_url, f.candidates_json,
               f.rows_json, f.status,
               u.sector AS universe_sector, c.sector AS classification_sector
        FROM value_rendered_filing_imports f
        LEFT JOIN value_stock_universe u ON u.symbol=f.symbol
        LEFT JOIN stock_classifications c ON c.symbol=f.symbol
        WHERE f.status='PARSED'
    """
    params: tuple[Any, ...] = ()
    if symbols:
        placeholders = ",".join("?" for _ in symbols)
        sql += f" AND f.symbol IN ({placeholders})"
        params = tuple(symbols)
    sql += " ORDER BY f.symbol, f.period_end, f.filing_date"
    return db.execute(sql, params).fetchall()


def _build_one(db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any] | None:
    try:
        candidates = json.loads(row["candidates_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        candidates = {}
    if not isinstance(candidates, dict):
        candidates = {}
    if not row["source_url"] or not row["period_end"] or not row["filing_date"]:
        return None
    sector = row["classification_sector"] or row["universe_sector"]
    if not sector:
        return None

    filing = row
    normalized, normalization_missing = _normalized_financials(filing, candidates)

    # Share count fallback (same period, alternate basis).
    estimated_shares = candidates.get("shares_approx")
    try:
        if estimated_shares is not None and float(estimated_shares) <= 0:
            estimated_shares = None
    except (TypeError, ValueError):
        estimated_shares = None
    if estimated_shares is None:
        fallback = _same_period_share_count(
            db, row["symbol"], row["period_end"], row["filing_key"], row["consolidation"])
        if fallback:
            estimated_shares = fallback["shares"]
            normalized["share_count"] = fallback["source"]
    normalized["share_count_approx"] = estimated_shares
    if estimated_shares is not None and "share_count_approx" not in normalized:
        normalized["share_count_approx"] = estimated_shares

    ttm, ttm_missing = _ttm_cash_flows(db, row["symbol"], filing)
    normalized["ttm"] = ttm
    normalization_missing = list(normalization_missing) + list(ttm_missing)

    ttm_income, ttm_income_missing = _ttm_income_statement(db, row["symbol"], filing)
    normalized["ttm_income_statement"] = ttm_income
    normalization_missing = normalization_missing + list(ttm_income_missing)

    annual, annual_missing = _annual_net_income_history(
        db, row["symbol"], row["consolidation"])
    normalized["annual_net_income_history"] = annual
    normalization_missing = [m for m in normalization_missing
                            if m not in {"latest_net_income", "previous_net_income"}]
    normalization_missing = normalization_missing + list(annual_missing)

    # ROE average equity (needs balance facts).
    balance_facts = _nse_balance_facts_for_period(db, row["symbol"], filing, row["period_end"])
    income_amounts = (ttm_income.get("amounts_crore") or {}) if isinstance(ttm_income, dict) else {}
    ttm_pat = income_amounts.get("net_income")
    ttm_pbt = income_amounts.get("pbt")
    ttm_finance = income_amounts.get("finance_cost")
    ttm_depreciation = income_amounts.get("depreciation")
    ratio_equity = balance_facts.get("owner_equity")
    total_equity = (normalized.get("amounts_crore") or {}).get("total_equity")
    if ratio_equity is None:
        ratio_equity = total_equity

    roe_opening_period_end = ttm_income.get("period_start") if isinstance(ttm_income, dict) else None
    if roe_opening_period_end:
        try:
            od = date.fromisoformat(str(roe_opening_period_end)[:10])
            if od.month == 4 and od.day == 1:
                od = date(od.year - 1, 3, 31)
            roe_opening_period_end = od.isoformat()
        except ValueError:
            roe_opening_period_end = None
    opening_balance_facts = _nse_balance_facts_for_period(
        db, row["symbol"], filing, roe_opening_period_end) if roe_opening_period_end else {}
    roe_average_equity = average_equity(
        opening_balance_facts.get("owner_equity"), balance_facts.get("owner_equity"))
    if roe_average_equity is None:
        roe_average_equity = average_equity(
            None, balance_facts.get("owner_equity"))
    normalized["nse_ratio_candidates"] = {
        "roe": {
            "value": None,
            "average_equity_crore": roe_average_equity,
            "closing_equity_crore": balance_facts.get("owner_equity") if balance_facts.get("owner_equity") is not None else total_equity,
            "opening_equity_crore": opening_balance_facts.get("owner_equity"),
        }
    }
    normalized["normalization_missing"] = normalization_missing

    basis_text = str(row["consolidation"] or normalized.get("statement_basis") or "").strip().lower()
    basis = basis_text if basis_text in {"consolidated", "standalone"} else "consolidated"

    values, missing, extra = pvf._row_values(normalized)

    # Record extra missing reasons from normalization.
    for m in normalization_missing:
        if m not in missing:
            missing[m] = "normalization missing"
    extra["missing"] = missing
    extra["normalization_missing"] = normalization_missing

    raw = {
        "money_unit": "INR_CRORE",
        "shares_unit": "count",
        "statement_basis_reported": normalized.get("statement_basis"),
        "statement_basis_fallback": basis_text not in {"consolidated", "standalone"},
        "normalization_version": "nse-derived-crore-v3",
        "source_filing_key": row["filing_key"],
        **extra,
    }
    record = {
        "symbol": row["symbol"],
        "sector": sector,
        "period_end": row["period_end"],
        "filing_date": row["filing_date"],
        "statement_basis": basis,
        "source_url": row["source_url"],
        "raw_json": json.dumps(raw, ensure_ascii=False, sort_keys=True, allow_nan=False),
        **values,
    }
    return record


def build_rows(db: sqlite3.Connection, symbols: set[str] | None = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows = _filing_rows(db, symbols)
    counts = {"filing_rows": len(rows), "fillable": 0, "skipped": 0,
              "missing_sector": 0, "missing_url": 0}
    output: list[dict[str, Any]] = []
    for row in rows:
        if not row["source_url"] or not row["period_end"] or not row["filing_date"]:
            counts["missing_url"] += 1
            counts["skipped"] += 1
            continue
        sector = row["classification_sector"] or row["universe_sector"]
        if not sector:
            counts["missing_sector"] += 1
            counts["skipped"] += 1
            continue
        try:
            record = _build_one(db, row)
        except Exception:
            counts["skipped"] += 1
            continue
        if record is None:
            counts["skipped"] += 1
            continue
        output.append(record)
        counts["fillable"] += 1
    return output, counts


def publish(db: sqlite3.Connection, *, apply: bool, symbols: list[str] | None = None) -> dict[str, Any]:
    wanted = {s.upper() for s in symbols} if symbols else None
    rows, counts = build_rows(db, wanted)
    report = {"apply": apply, **counts, "rows_to_write": len(rows)}
    if not apply:
        report["rows_written"] = 0
        return report
    columns = ["symbol", "sector", "period_end", "filing_date", "statement_basis",
               "source_url", *pvf.ALL_COLUMNS, "raw_json"]
    updates = ", ".join(f"{c}=excluded.{c}" for c in columns[1:])
    sql = (f"INSERT INTO value_financials({','.join(columns)}) "
           f"VALUES({','.join('?' for _ in columns)}) "
           f"ON CONFLICT(symbol, period_end, filing_date, statement_basis, source_url) "
           f"DO UPDATE SET {updates}")
    db.executemany(sql, [tuple(r[c] for c in columns) for r in rows])
    db.commit()
    report["rows_written"] = len(rows)
    report["table_rows"] = db.execute("SELECT COUNT(*) FROM value_financials").fetchone()[0]
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--symbol", action="append", dest="symbols")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=300) as db:
        report = publish(db, apply=args.apply, symbols=args.symbols)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()