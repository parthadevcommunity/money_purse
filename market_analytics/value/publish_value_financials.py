"""Fill ``value_financials`` from the NSE filing statement values.

Each row is one symbol and one NSE rendered filing. It copies the values from
``value_metric_input_inventory.normalized_financials_json``, which holds the
statement items in INR crore, plus the filing ``source_url`` from
``value_rendered_filing_imports``.

Field mapping (money in INR crore, shares in count):

* ``shares``                 share count from ``share_count`` (else the NSE
                             approximate count); the source is kept in
                             ``raw_json``
* ``total_equity``           ``amounts_crore.total_equity``
* ``avg_equity``             ``nse_ratio_candidates.roe.average_equity_crore``
* ``total_debt``, ``cash``   ``amounts_crore``
* ``ttm_cfo``, ``ttm_capex`` ``ttm.amounts_crore`` (NSE TTM build)
* ``ttm_net_income``         ``ttm_income_statement.amounts_crore.net_income``
* ``ttm_ebitda``             TTM PBT + finance cost + depreciation
* ``ttm_ebit``               TTM PBT + finance cost
* ``capital_employed``       owner equity (or total equity) + total debt
* ``previous_ttm_net_income`` stays ``NULL``: the inventory keeps annual net
                             income history, not the prior TTM net income

A value that is missing stays ``NULL`` and the reason goes into
``raw_json["missing"]``. A symbol is skipped when it has no NSE filing URL or
the period end and filing date do not match the rendered filing.

Run without ``--apply`` to see the decision only. A re-run updates the same
rows, it does not add copies.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"

MONEY_COLUMNS = (
    "ttm_net_income", "ttm_ebitda", "ttm_cfo", "ttm_capex", "total_equity",
    "avg_equity", "total_debt", "cash", "ttm_ebit", "capital_employed",
    "previous_ttm_net_income",
)
ALL_COLUMNS = ("shares", *MONEY_COLUMNS)


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _sum(*values: float | None) -> float | None:
    if any(value is None for value in values):
        return None
    return sum(values)  # type: ignore[arg-type]


def _row_values(normalized: dict[str, Any]) -> tuple[dict[str, float | None], dict[str, str], dict[str, Any]]:
    amounts = normalized.get("amounts_crore") or {}
    ttm = (normalized.get("ttm") or {}).get("amounts_crore") or {}
    income_section = normalized.get("ttm_income_statement") or {}
    income = income_section.get("amounts_crore") or {}
    ratios = normalized.get("nse_ratio_candidates") or {}
    roe = ratios.get("roe") or {}

    pbt = _number(income.get("pbt"))
    finance = _number(income.get("finance_cost"))
    depreciation = _number(income.get("depreciation"))
    total_debt = _number(amounts.get("total_debt"))
    total_equity = _number(amounts.get("total_equity"))
    owner_equity = _number(roe.get("closing_equity_crore"))
    capital_base = owner_equity if owner_equity is not None else total_equity

    share_count = normalized.get("share_count") or {}
    shares = _number(share_count.get("value"))
    shares_source: dict[str, Any]
    if shares is not None:
        shares_source = {key: share_count.get(key) for key in
                         ("source", "ticker", "fetched_at", "source_url", "source_label",
                          "status", "verification_date") if share_count.get(key) is not None}
        shares_status = "exact" if share_count.get("source_url") else "reported"
    else:
        shares = _number(normalized.get("share_count_approx"))
        shares_source = {"source": "NSE paid-up share capital / face value (approximate)"}
        shares_status = "approximate"
    if shares is not None and shares <= 0:
        shares = None

    values = {
        "shares": shares,
        "ttm_net_income": _number(income.get("net_income")),
        "ttm_ebitda": _sum(pbt, finance, depreciation),
        "ttm_cfo": _number(ttm.get("operating_cash_flow")),
        "ttm_capex": _number(ttm.get("capex")),
        "total_equity": total_equity,
        "avg_equity": _number(roe.get("average_equity_crore")),
        "total_debt": total_debt,
        "cash": _number(amounts.get("cash")),
        "ttm_ebit": _sum(pbt, finance),
        "capital_employed": _sum(capital_base, total_debt),
        "previous_ttm_net_income": None,
    }

    field_sources = {
        "ttm_net_income": {"source": "NSE rendered filing TTM",
                           "status": income_section.get("status"),
                           "period_start": income_section.get("period_start"),
                           "period_end": income_section.get("period_end")},
        "ttm_ebitda": {"source": "NSE rendered filing TTM",
                       "formula": "pbt + finance_cost + depreciation",
                       "period_end": income_section.get("period_end")},
        "ttm_ebit": {"source": "NSE rendered filing TTM",
                     "formula": "pbt + finance_cost",
                     "period_end": income_section.get("period_end")},
        "ttm_cfo": {"source": "NSE rendered filing TTM",
                    "status": (normalized.get("ttm") or {}).get("status"),
                    "period_start": (normalized.get("ttm") or {}).get("period_start"),
                    "period_end": (normalized.get("ttm") or {}).get("period_end")},
        "ttm_capex": {"source": "NSE rendered filing TTM",
                      "status": (normalized.get("ttm") or {}).get("status"),
                      "period_start": (normalized.get("ttm") or {}).get("period_start"),
                      "period_end": (normalized.get("ttm") or {}).get("period_end")},
        "total_equity": {"source": "NSE rendered filing",
                         "equity_includes_nci": normalized.get("equity_includes_nci")},
        "avg_equity": {"source": "NSE rendered filing",
                       "formula": "opening and closing owner equity average",
                       "opening_equity_crore": _number(roe.get("opening_equity_crore")),
                       "closing_equity_crore": owner_equity},
        "total_debt": {"source": "NSE rendered filing"},
        "cash": {"source": "NSE rendered filing"},
        "capital_employed": {"source": "NSE rendered filing",
                             "formula": "owner equity (else total equity) + total debt",
                             "equity_used": "owner_equity" if owner_equity is not None else "total_equity"},
        "shares": shares_source,
    }
    missing: dict[str, str] = {
        "previous_ttm_net_income": "inventory keeps annual net income history, "
                                   "not the prior TTM net income",
    }
    for column in ALL_COLUMNS:
        if values[column] is None and column not in missing:
            missing[column] = "value is NULL in normalized_financials_json"
    if shares is None:
        missing["shares"] = "no share count (no value and no approximate count)"
    extra = {
        "field_sources": field_sources,
        "missing": missing,
        "shares_status": shares_status,
        "annual_net_income_history": normalized.get("annual_net_income_history"),
        "ttm_income_statement_status": income_section.get("status"),
        "ttm_status": (normalized.get("ttm") or {}).get("status"),
        "reporting_period": normalized.get("reporting_period"),
        "audit_status_ytd": normalized.get("audit_status_ytd"),
        "equity_includes_nci": normalized.get("equity_includes_nci"),
        "normalization_version": normalized.get("normalization_version"),
    }
    return values, missing, extra


def build_rows(db: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, int]]:
    db.row_factory = sqlite3.Row
    rows = db.execute("""
        SELECT i.symbol, i.normalized_financials_json, i.nse_period_end, i.nse_filing_date,
               i.nse_consolidation, i.normalization_version, i.nse_filing_key,
               r.period_end AS filing_period_end, r.filing_date AS filing_date_imported,
               r.source_url, u.sector AS universe_sector, c.sector AS classification_sector
        FROM value_metric_input_inventory i
        LEFT JOIN value_rendered_filing_imports r ON r.filing_key=i.nse_filing_key
        LEFT JOIN value_stock_universe u ON u.symbol=i.symbol
        LEFT JOIN stock_classifications c ON c.symbol=i.symbol
        ORDER BY i.symbol
    """).fetchall()

    counts = {"inventory_rows": len(rows), "missing_normalized": 0, "missing_filing_url": 0,
              "filing_mismatch": 0, "missing_sector": 0, "fillable": 0}
    output: list[dict[str, Any]] = []
    for row in rows:
        try:
            normalized = json.loads(row["normalized_financials_json"] or "null")
        except json.JSONDecodeError:
            normalized = None
        if not isinstance(normalized, dict):
            counts["missing_normalized"] += 1
            continue
        if not row["source_url"] or not row["nse_period_end"] or not row["nse_filing_date"]:
            counts["missing_filing_url"] += 1
            continue
        if (row["filing_period_end"] != row["nse_period_end"]
                or row["filing_date_imported"] != row["nse_filing_date"]):
            counts["filing_mismatch"] += 1
            continue
        sector = row["classification_sector"] or row["universe_sector"]
        if not sector:
            counts["missing_sector"] += 1
            continue
        values, missing, extra = _row_values(normalized)
        basis_text = str(row["nse_consolidation"] or normalized.get("statement_basis") or "").strip().lower()
        basis = basis_text if basis_text in {"consolidated", "standalone"} else "consolidated"
        raw = {
            "money_unit": "INR_CRORE",
            "shares_unit": "count",
            "statement_basis_reported": normalized.get("statement_basis"),
            "statement_basis_fallback": basis_text not in {"consolidated", "standalone"},
            "normalization_version": row["normalization_version"],
            "source_filing_key": row["nse_filing_key"],
            **extra,
        }
        record = {
            "symbol": row["symbol"], "sector": sector,
            "period_end": row["nse_period_end"], "filing_date": row["nse_filing_date"],
            "statement_basis": basis, "source_url": row["source_url"],
            "raw_json": json.dumps(raw, ensure_ascii=False, sort_keys=True, allow_nan=False),
            **values,
        }
        output.append(record)
        counts["fillable"] += 1
    return output, counts


def publish(db: sqlite3.Connection, *, apply: bool, symbols: list[str] | None = None) -> dict[str, Any]:
    rows, counts = build_rows(db)
    if symbols:
        wanted = {symbol.upper() for symbol in symbols}
        rows = [row for row in rows if row["symbol"] in wanted]
    report: dict[str, Any] = {"apply": apply, **counts, "rows_to_write": len(rows)}
    if not apply:
        report["rows_written"] = 0
        return report
    columns = ["symbol", "sector", "period_end", "filing_date", "statement_basis",
               "source_url", *ALL_COLUMNS, "raw_json"]
    updates = ", ".join(f"{column}=excluded.{column}" for column in columns[1:])
    sql = (f"INSERT INTO value_financials({','.join(columns)}) "
           f"VALUES({','.join('?' for _ in columns)}) "
           f"ON CONFLICT(symbol, period_end, filing_date, statement_basis, source_url) "
           f"DO UPDATE SET {updates}")
    db.executemany(sql, [tuple(row[column] for column in columns) for row in rows])
    db.commit()
    report["rows_written"] = len(rows)
    report["table_rows"] = db.execute("SELECT COUNT(*) FROM value_financials").fetchone()[0]
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--symbol", action="append", dest="symbols",
                        help="Limit to this symbol; repeatable")
    parser.add_argument("--apply", action="store_true",
                        help="Write value_financials; without it the run is a dry run")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=60) as db:
        report = publish(db, apply=args.apply, symbols=args.symbols)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
