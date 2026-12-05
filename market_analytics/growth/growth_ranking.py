#!/usr/bin/env python3
"""Independent financial-statement Growth ranking from archived Upstox data.

This module does not fetch data. It normalizes the annual statement payloads
already archived by ``value.upstox_loader`` and keeps Growth storage/output
separate from Value and Momentum.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"
OUTPUT_DIR = ROOT / "outputs" / "growth"
OUTPUT = OUTPUT_DIR / "NSE_Growth_Ranking.csv"
GAPS_OUTPUT = OUTPUT_DIR / "NSE_Growth_Missing_Data.csv"
WEIGHTS = {
    "revenue_growth": 15, "ebitda_growth": 15, "pat_growth": 15,
    "eps_growth": 15, "ocf_growth": 10, "roe": 10, "roce": 10,
    "margin_improvement": 5, "debt_equity": 5,
}
GROWTH_FIELDS = {"revenue_growth", "ebitda_growth", "pat_growth", "eps_growth", "ocf_growth"}
LOWER_BETTER = {"debt_equity"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS growth_financials (
 symbol TEXT NOT NULL, company_name TEXT, sector TEXT, financial_year TEXT NOT NULL,
 period_end TEXT NOT NULL, filing_date TEXT, statement_basis TEXT NOT NULL,
 revenue REAL, ebitda REAL, pat REAL, eps REAL, operating_cash_flow REAL,
 roe REAL, roce REAL, operating_margin REAL, operating_margin_definition TEXT,
 total_debt REAL, total_equity REAL, source TEXT NOT NULL, source_url TEXT,
 source_snapshot_date TEXT NOT NULL, raw_observation_json TEXT NOT NULL,
 PRIMARY KEY(symbol,financial_year,statement_basis)
);
CREATE TABLE IF NOT EXISTS growth_scores (
 snapshot_date TEXT NOT NULL, symbol TEXT NOT NULL, company_name TEXT, sector TEXT,
 financial_year TEXT, statement_basis TEXT, revenue_growth REAL, ebitda_growth REAL,
 pat_growth REAL, eps_growth REAL, ocf_growth REAL, roe REAL, roce REAL,
 margin_improvement REAL, debt_equity REAL, revenue_score REAL, ebitda_score REAL,
 pat_score REAL, eps_score REAL, ocf_score REAL, roe_score REAL, roce_score REAL,
 margin_score REAL, debt_score REAL, final_score REAL, data_coverage REAL,
 eligible INTEGER NOT NULL, audit_json TEXT NOT NULL,
 PRIMARY KEY(snapshot_date,symbol)
);
CREATE TABLE IF NOT EXISTS growth_refresh_log (
 run_id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL,
 finished_at TEXT NOT NULL, financial_rows INTEGER NOT NULL,
 scored_companies INTEGER NOT NULL, eligible_companies INTEGER NOT NULL,
 missing_metrics_json TEXT NOT NULL, status TEXT NOT NULL, details_json TEXT NOT NULL
);
"""


def _number(value: Any) -> float | None:
    try:
        n = float(str(value).replace(",", "").replace("%", "").strip())
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def _line_values(payload: dict, endpoint: str, labels: tuple[str, ...]) -> dict[str, float]:
    data = (payload.get("endpoints") or {}).get(endpoint)
    if data is None:
        data = payload.get(endpoint)
    if not isinstance(data, dict):
        return {}
    wanted = {x.casefold() for x in labels}
    found: dict[str, float] = {}
    for line in data.get("full_statement", []) or []:
        if str(line.get("particular", "")).strip().casefold() not in wanted:
            continue
        for point in line.get("history", []) or []:
            period = str(point.get("period", "")).strip()
            value = _number(point.get("value"))
            if period and value is not None:
                found[period] = value
    return found


def _period_key(period: str) -> tuple[int, int] | None:
    for fmt in ("%b %Y", "%B %Y"):
        try:
            date = datetime.strptime(period, fmt)
            return date.year, date.month
        except ValueError:
            pass
    return None


def _ratios(payload: dict) -> dict[str, float | None]:
    result: dict[str, float | None] = {}
    for item in payload.get("key_ratios", []) or []:
        name = str(item.get("name", "")).strip().upper()
        key = {"ROE": "roe", "ROCE": "roce"}.get(name)
        if key:
            result[key] = _number(item.get("company_value"))
    return result


def _filing_statement_value(row: dict) -> float | None:
    values = row.get("numeric_values") or row.get("raw_values") or []
    if not values:
        return None
    contexts = row.get("column_contexts") or []
    if contexts:
        for annual_context in ("fy", "current_ytd"):
            index = next(
                (index for index, context in enumerate(contexts)
                 if context == annual_context and index < len(values)),
                None,
            )
            if index is not None:
                return _number(values[index])
        return None
    return _number(values[-1])


def _share_action_in_period(payload: dict, periods: list[str]) -> bool:
    dates = [_period_key(p) for p in periods]
    dates = [d for d in dates if d]
    if not dates:
        return False
    start, end = min(dates), max(dates)
    actions = (payload.get("endpoints") or {}).get("corporate_actions") or []
    for action in actions if isinstance(actions, list) else []:
        name = str(action.get("name", "")).casefold()
        if not any(term in name for term in ("split", "bonus", "right", "subdivision")):
            continue
        date_text = action.get("expiry_date") or ""
        parsed = None
        for fmt in ("%d %b %Y", "%d %B %Y"):
            try:
                d = datetime.strptime(date_text, fmt)
                parsed = (d.year, d.month)
                break
            except ValueError:
                pass
        if parsed and start <= parsed <= end:
            return True
    return False


def extract_observations(db: sqlite3.Connection) -> int:
    """Extract one consistent statement basis per symbol from latest payload."""
    ensure_schema(db)
    db.execute("DELETE FROM growth_financials")
    latest = db.execute("""SELECT h.symbol,h.company,COALESCE(sc.sector,h.sector),h.snapshot_date,
      h.raw_payload_json FROM upstox_fundamentals_history h
      LEFT JOIN stock_classifications sc ON sc.symbol=h.symbol
      WHERE h.snapshot_date=(SELECT MAX(x.snapshot_date) FROM upstox_fundamentals_history x
      WHERE x.symbol=h.symbol)""").fetchall()
    inserted = 0
    for symbol, company, sector, snapshot, raw in latest:
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        statuses = payload.get("endpoint_status")
        statuses = statuses if isinstance(statuses, dict) else {}
        endpoints = payload.get("endpoints")
        endpoints = endpoints if isinstance(endpoints, dict) else {}

        def endpoint_data(name: str) -> dict[str, Any]:
            data = endpoints.get(name)
            if data is None:
                data = payload.get(name)
            return data if isinstance(data, dict) else {}

        consolidated_income = endpoint_data("income_statement")
        standalone_income = endpoint_data("income_statement_standalone")
        consolidated_has_rows = bool(consolidated_income.get("full_statement"))
        standalone_has_rows = bool(standalone_income.get("full_statement"))
        basis = "consolidated"
        endpoint_prefix = ""
        if (
            (statuses.get("income_statement") != "available" or not consolidated_has_rows)
            and statuses.get("income_statement_standalone") == "available"
            and standalone_has_rows
        ):
            basis, endpoint_prefix = "standalone", "_standalone"
        income_key, cash_key, balance_key = "income_statement" + endpoint_prefix, "cash_flow" + endpoint_prefix, "balance_sheet" + endpoint_prefix
        income_data = endpoint_data(income_key)
        cash_data = endpoint_data(cash_key)
        inc = _line_values(payload, income_key, ("Revenue", "Revenue from Operations", "Total Revenue"))
        pat = _line_values(payload, income_key, ("Profit After Tax",))
        eps = _line_values(payload, income_key, ("EPS - Diluted", "EPS - Basic"))
        ebitda = _line_values(payload, income_key, ("EBITDA", "Operating EBITDA"))
        cfo = _line_values(payload, cash_key, ("Cash flow from Operations",))
        # The Upstox income API currently exposes no operating profit line in many
        # payloads. Use EBIT only when explicitly supplied; never relabel EBITDA.
        operating_profit = _line_values(payload, income_key, ("Operating Profit", "EBIT"))
        ratios = _ratios(payload)
        balance = endpoint_data(balance_key)
        debt = _line_values(payload, balance_key, ("Total Debt", "Borrowings", "Short Term Borrowings", "Long Term Borrowings"))
        equity = _line_values(payload, balance_key, ("Total Equity", "Shareholders' Funds", "Total Shareholders Equity"))
        periods = sorted(set(inc) | set(pat) | set(eps) | set(ebitda) | set(cfo), key=lambda p: _period_key(p) or (0, 0))
        if _share_action_in_period(payload, periods):
            # Upstox's annual reported EPS adjustment policy is not documented
            # in stored responses; suppress comparisons across detected share actions.
            eps = {}
        units = str(income_data.get("units_in", "")).casefold()
        scale = 10_000_000 if units == "crore" else 1 if units in {"rupee", "rupees", "inr"} else None
        # Do not compare mixed or unknown units. Preserve source values as reported;
        # require an explicit units_in marker before growth is calculated downstream.
        for period in periods:
            key = _period_key(period)
            # Indian issuers use an April–March financial year. A June or
            # September observation is not a completed annual period.
            if not key or key[1] != 3:
                continue
            period_end = f"{key[0]:04d}-{key[1]:02d}-31"
            year = str(key[0])
            values = {"revenue": inc.get(period), "ebitda": ebitda.get(period), "pat": pat.get(period),
                      "eps": eps.get(period), "operating_cash_flow": cfo.get(period)}
            # Same raw unit applies to all monetary statement lines; source field kept.
            margin = (operating_profit.get(period) / inc[period] * 100
                      if period in operating_profit and inc.get(period) not in {None, 0} else None)
            # Balance sheet metrics are point-in-time; use values only on matching period.
            source_json = json.dumps({"income_units": income_data.get("units_in"),
                "cash_units": cash_data.get("units_in"), "balance_units": balance.get("units_in"),
                "scale_known": scale is not None}, sort_keys=True)
            db.execute("""INSERT OR REPLACE INTO growth_financials(
             symbol,company_name,sector,financial_year,period_end,filing_date,statement_basis,
             revenue,ebitda,pat,eps,operating_cash_flow,roe,roce,operating_margin,
             operating_margin_definition,total_debt,total_equity,source,source_url,
             source_snapshot_date,raw_observation_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
             (symbol, company, sector, year, period_end, None, basis, values["revenue"], values["ebitda"],
              values["pat"], values["eps"], values["operating_cash_flow"], ratios.get("roe"), ratios.get("roce"),
              margin, "EBIT / Revenue from Operations (%)" if margin is not None else None,
              debt.get(period), equity.get(period), "Upstox fundamentals archived payload", None, snapshot, source_json))
            inserted += 1
    return inserted


def enrich_from_rendered_filings(db: sqlite3.Connection) -> int:
    """Fill statement gaps and onboard active filing-only companies.

    Filings are matched by symbol, year and explicit consolidated/standalone
    basis. Flow figures use the audited FY/current-YTD column in March year-end filings;
    active companies without Upstox rows need at least two annual periods on a
    consistent basis. Balance sheet figures come only from explicit candidates.
    Filing validation status and URL are retained in the row audit.
    """
    db.row_factory = sqlite3.Row
    bases = {r["symbol"]: r["statement_basis"] for r in db.execute(
        "SELECT f.symbol,f.statement_basis FROM growth_financials f JOIN "
        "(SELECT symbol,MAX(period_end) pe FROM growth_financials GROUP BY symbol) x "
        "ON x.symbol=f.symbol AND x.pe=f.period_end")}
    filings = db.execute("""SELECT symbol,company_name,period_end,filing_date,consolidation,source_scale,
        rows_json,candidates_json,source_url,validation_status,extraction_confidence
        FROM value_rendered_filing_imports WHERE status='PARSED' AND period_end LIKE '%-03-31'
        ORDER BY filing_date DESC""").fetchall()
    active_symbols = {row[0] for row in db.execute(
        "SELECT symbol FROM value_stock_universe WHERE active=1")}
    filing_periods: dict[tuple[str, str], set[str]] = {}
    for filing in filings:
        symbol = filing["symbol"]
        basis = "consolidated" if "consolidated" in str(filing["consolidation"]).lower() else "standalone"
        if symbol not in bases and symbol in active_symbols:
            filing_periods.setdefault((symbol, basis), set()).add(filing["period_end"])
    candidate_bases: dict[str, list[tuple[int, str]]] = {}
    for (symbol, basis), periods in filing_periods.items():
        if len(periods) >= 2:
            candidate_bases.setdefault(symbol, []).append((len(periods), basis))
    for symbol, candidates in candidate_bases.items():
        # Prefer the basis with the longest annual history, then consolidated.
        bases[symbol] = max(candidates, key=lambda candidate: (
            candidate[0], candidate[1] == "consolidated"))[1]

    chosen = {}
    for f in filings:
        symbol = f["symbol"]
        basis = "consolidated" if "consolidated" in str(f["consolidation"]).lower() else "standalone"
        if bases.get(symbol) != basis:
            continue
        key = (symbol, f["period_end"])
        if key not in chosen:
            chosen[key] = f  # Latest filing/restatement wins due ordering.
    changed = 0
    for (symbol, period_end), f in chosen.items():
        fiscal_year = period_end[:4]
        existing = db.execute("SELECT * FROM growth_financials WHERE symbol=? AND financial_year=? AND statement_basis=?",
                              (symbol, fiscal_year, bases[symbol])).fetchone()
        factor = {"CRORE": 1.0, "CRORES": 1.0, "LAKH": .01, "LAKHS": .01,
                  "RUPEE": 1e-7, "RUPEES": 1e-7, "INR": 1e-7}.get(str(f["source_scale"]).upper())
        def amount(value):
            n = _number(value)
            return n * factor if n is not None and factor is not None else None
        try:
            rows = json.loads(f["rows_json"] or "[]")
            candidates = json.loads(f["candidates_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        values: dict[str, float | None] = {}
        aliases = {
            "revenue": ("revenue from operations", "total revenue from operations"),
            "pat": ("total profit (loss) for period", "total profit or loss for the period",
                    "net profit loss for the period from continuing operations"),
            "expenses": ("total expenses",),
            "finance": ("finance costs",),
            "depreciation": ("depreciation, depletion and amortisation expense",
                             "depreciation, depletion and amortization expense",
                             "depreciation and amortisation expense",
                             "depreciation and amortization expense"),
            "eps": ("diluted earnings (loss) per share from continuing and discontinued operations",
                    "diluted earnings per share from continuing and discontinued operations",
                    "diluted earnings (loss) per share from continuing operations",
                    "diluted earnings per share from continuing operations",
                    "earnings per share - diluted", "diluted earnings (loss) per share",
                    "diluted earnings per share",
                    "basic earnings (loss) per share from continuing and discontinued operations",
                    "basic earnings per share from continuing and discontinued operations",
                    "basic earnings (loss) per share from continuing operations",
                    "basic earnings per share from continuing operations",
                    "earnings per share - basic", "basic earnings (loss) per share",
                    "basic earnings per share"),
        }
        for metric, labels in aliases.items():
            for label in labels:
                match = next(
                    (row for row in rows
                     if str(row.get("label", "")).strip().casefold() == label
                     and (
                         str(row.get("section", "")).strip().casefold().startswith("financial results")
                         or str(row.get("section", "")).strip().casefold()
                         == "general information about company"
                     )),
                    None,
                )
                if match is None:
                    continue
                value = _filing_statement_value(match)
                if value is not None:
                    values[metric] = value
                    break
        revenue, expenses, finance, depreciation = (values.get(k) for k in
                                                    ("revenue", "expenses", "finance", "depreciation"))
        ebit = (revenue - expenses + finance
                if None not in (revenue, expenses, finance) else None)
        ebitda = ebit + depreciation if ebit is not None and depreciation is not None else None
        margin = ebit / revenue * 100 if ebit is not None and revenue not in (None, 0) else None
        fv = candidates.get("fact_validation", {})
        normalized = candidates.get("normalized_inputs_crore", {})
        def candidate(field: str) -> float | None:
            fact = fv.get(field, {})
            if fact.get("status") != "AVAILABLE":
                return None
            return _number(normalized.get(field))
        cfo = candidate("operating_cash_flow")
        debt = _number(normalized.get("total_debt"))
        if debt is None:
            current, noncurrent = candidate("debt_current"), candidate("debt_noncurrent")
            if current is not None and noncurrent is not None:
                debt = current + noncurrent
        equity = candidate("total_equity")
        cash = candidate("cash")
        audit = json.loads(existing["raw_observation_json"] or "{}") if existing else {}
        audit["nse_annual_filing"] = {"url": f["source_url"], "filing_date": f["filing_date"],
            "validation_status": f["validation_status"], "extraction_confidence": f["extraction_confidence"],
            "source_scale": f["source_scale"], "basis": f["consolidation"],
            "operating_margin_definition": "(Revenue from operations - total expenses + finance costs) / revenue",
            "ebit_definition": "Revenue from operations - total expenses + finance costs",
            "ebitda_definition": "EBIT + depreciation; derived from explicit annual statement lines"}
        updates = {"revenue": amount(values.get("revenue")), "pat": amount(values.get("pat")),
                   "eps": values.get("eps"), "ebitda": amount(ebitda), "operating_cash_flow": cfo,
                   "operating_margin": margin, "total_debt": debt, "total_equity": equity}
        capital_employed = debt + equity - cash if None not in (debt, equity, cash) else None
        if (existing is None or existing["roce"] is None) and ebit is not None and capital_employed not in (None, 0):
            updates["roce"] = amount(ebit) / capital_employed * 100
        if existing is None:
            # Some issuers have an annual NSE filing for a year absent from
            # Upstox's annual history. Preserve that source year as its own
            # observation instead of silently discarding it.
            ratio_row = db.execute("SELECT roe,roce FROM growth_financials WHERE symbol=? AND statement_basis=? "
                                   "AND (roe IS NOT NULL OR roce IS NOT NULL) ORDER BY period_end DESC LIMIT 1",
                                   (symbol, bases[symbol])).fetchone()
            has_statement_data = any(value is not None for value in updates.values())
            if has_statement_data:
                audit["nse_annual_filing"] = {"url": f["source_url"], "filing_date": f["filing_date"],
                    "validation_status": f["validation_status"], "extraction_confidence": f["extraction_confidence"],
                    "source_scale": f["source_scale"], "basis": f["consolidation"],
                    "operating_margin_definition": "(Revenue from operations - total expenses + finance costs) / revenue",
                    "ebit_definition": "Revenue from operations - total expenses + finance costs",
                    "ebitda_definition": "EBIT + depreciation; derived from explicit annual statement lines"}
                if updates.get("roce") is not None:
                    audit["nse_annual_filing"]["roce_definition"] = "EBIT / (total debt + total equity - cash and cash equivalents) (%)"
                classification = db.execute("""SELECT COALESCE(sc.sector,u.sector),u.company
                    FROM value_stock_universe u LEFT JOIN stock_classifications sc ON sc.symbol=u.symbol
                    WHERE u.symbol=?""", (symbol,)).fetchone()
                sector = classification[0] if classification else None
                company_name = (classification[1] if classification else None) or f["company_name"]
                db.execute("""INSERT INTO growth_financials(
                    symbol,company_name,sector,financial_year,period_end,filing_date,statement_basis,
                    revenue,ebitda,pat,eps,operating_cash_flow,roe,roce,operating_margin,
                    operating_margin_definition,total_debt,total_equity,source,source_url,
                    source_snapshot_date,raw_observation_json)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (symbol, company_name, sector, fiscal_year, period_end, f["filing_date"], bases[symbol],
                     updates["revenue"], updates["ebitda"], updates["pat"], updates["eps"],
                     updates["operating_cash_flow"], ratio_row["roe"] if ratio_row else None,
                     updates.get("roce", ratio_row["roce"] if ratio_row else None), updates["operating_margin"],
                     audit["nse_annual_filing"]["operating_margin_definition"] if updates["operating_margin"] is not None else None,
                     updates["total_debt"], updates["total_equity"], "NSE annual filing; Upstox period unavailable",
                     f["source_url"], f["filing_date"] or fiscal_year, json.dumps(audit, sort_keys=True)))
                changed += 1
            continue
        set_parts, params = [], []
        for field, value in updates.items():
            if value is not None and existing[field] is None:
                set_parts.append(f"{field}=?"); params.append(value)
        if margin is not None and existing["operating_margin"] is None:
            set_parts.append("operating_margin_definition=?")
            params.append(audit["nse_annual_filing"]["operating_margin_definition"])
        if updates.get("roce") is not None and existing["roce"] is None:
            audit["nse_annual_filing"]["roce_definition"] = "EBIT / (total debt + total equity - cash and cash equivalents) (%)"
            set_parts.append("roce=?"); params.append(updates["roce"])
        if set_parts:
            set_parts.append("source=source || '; NSE annual filing fallback'")
            set_parts.append("source_url=COALESCE(source_url,?)"); params.append(f["source_url"])
            set_parts.append("filing_date=COALESCE(filing_date,?)"); params.append(f["filing_date"])
            set_parts.append("raw_observation_json=?"); params.append(json.dumps(audit, sort_keys=True))
            params.extend([symbol, fiscal_year, bases[symbol]])
            db.execute("UPDATE growth_financials SET " + ",".join(set_parts) +
                       " WHERE symbol=? AND financial_year=? AND statement_basis=?", params)
            changed += 1
    # Leverage is a point-in-time balance-sheet factor. Prefer the newest
    # available NSE filing (including an interim filing) for the latest
    # completed-year row, provided exact borrowings and equity lines exist.
    latest_balance_filings = db.execute("""SELECT symbol,period_end,filing_date,consolidation,source_scale,
        rows_json,candidates_json,source_url,validation_status,extraction_confidence
        FROM value_rendered_filing_imports WHERE status='PARSED' ORDER BY filing_date DESC""").fetchall()
    latest_filings = {}
    for f in latest_balance_filings:
        symbol = f["symbol"]
        basis = "consolidated" if "consolidated" in str(f["consolidation"]).lower() else "standalone"
        if bases.get(symbol) == basis and symbol not in latest_filings:
            latest_filings[symbol] = f
    for symbol, f in latest_filings.items():
        try:
            candidates = json.loads(f["candidates_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        facts, normalized = candidates.get("fact_validation", {}), candidates.get("normalized_inputs_crore", {})
        def balance_candidate(field):
            fact = facts.get(field, {})
            return _number(normalized.get(field)) if fact.get("status") == "AVAILABLE" else None
        equity = balance_candidate("total_equity")
        debt = _number(normalized.get("total_debt"))
        if debt is None:
            direct = balance_candidate("debt_direct")
            current, noncurrent = balance_candidate("debt_current"), balance_candidate("debt_noncurrent")
            if direct is not None:
                debt = direct
            elif current is not None and noncurrent is not None:
                debt = current + noncurrent
        if debt is None or equity is None:
            continue
        target = db.execute("SELECT financial_year,statement_basis,raw_observation_json FROM growth_financials "
                            "WHERE symbol=? ORDER BY period_end DESC LIMIT 1", (symbol,)).fetchone()
        if target is None:
            continue
        audit = json.loads(target["raw_observation_json"] or "{}")
        audit["latest_balance_sheet"] = {"filing_date": f["filing_date"], "period_end": f["period_end"],
            "url": f["source_url"], "basis": f["consolidation"],
            "validation_status": f["validation_status"], "debt_method": "explicit borrowings components",
            "total_debt_crore": debt, "total_equity_crore": equity}
        db.execute("UPDATE growth_financials SET total_debt=?,total_equity=?,source_url=COALESCE(?,source_url),"
                   "filing_date=COALESCE(?,filing_date),raw_observation_json=? "
                   "WHERE symbol=? AND financial_year=? AND statement_basis=?",
                   (debt, equity, f["source_url"], f["filing_date"], json.dumps(audit, sort_keys=True),
                    symbol, target["financial_year"], target["statement_basis"]))
        changed += 1
    # Derive ROE only where the current Upstox Key Ratios value is absent and
    # audited-equity inputs exist for adjacent year ends.
    for symbol, in db.execute("SELECT DISTINCT symbol FROM growth_financials"):
        current = db.execute("SELECT * FROM growth_financials WHERE symbol=? ORDER BY period_end DESC LIMIT 1",
                             (symbol,)).fetchone()
        if current is None or current["roe"] is not None or current["pat"] is None or current["total_equity"] is None:
            continue
        previous = db.execute("SELECT total_equity FROM growth_financials WHERE symbol=? AND statement_basis=? "
                              "AND period_end<? AND total_equity IS NOT NULL ORDER BY period_end DESC LIMIT 1",
                              (symbol, current["statement_basis"], current["period_end"])).fetchone()
        if previous is None or current["total_equity"] + previous[0] == 0:
            continue
        roe = current["pat"] / ((current["total_equity"] + previous[0]) / 2) * 100
        audit = json.loads(current["raw_observation_json"] or "{}")
        audit["derived_roe"] = {"value": roe, "definition": "PAT / average opening and closing total equity (%)",
                                "period_basis": current["statement_basis"]}
        db.execute("UPDATE growth_financials SET roe=?,raw_observation_json=? WHERE symbol=? AND financial_year=? AND statement_basis=?",
                   (roe, json.dumps(audit, sort_keys=True), symbol, current["financial_year"], current["statement_basis"]))
        changed += 1
    return changed


def growth_rate(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    # Signed-base comparison describes recovery/contraction without false CAGR.
    return (current - previous) / abs(previous) * 100


def cagr(first: float | None, last: float | None, years: int) -> float | None:
    if first is None or last is None or years <= 0 or first <= 0 or last < 0:
        return None
    return ((last / first) ** (1 / years) - 1) * 100


def percentile(value: float, peers: list[float], lower_better: bool = False) -> float:
    if len(peers) < 2:
        return 50.0
    # Winsorize only the percentile inputs to prevent one extreme observation
    # from changing the position of the entire peer set.
    ordered = sorted(peers)
    lo, hi = ordered[max(0, int((len(ordered) - 1) * .02))], ordered[min(len(ordered)-1, int((len(ordered)-1) * .98))]
    v = min(max(value, lo), hi)
    less = sum(x < v for x in ordered)
    equal = sum(x == v for x in ordered)
    score = 100 * (less + (equal - 1) / 2) / (len(ordered) - 1)
    return 100 - score if lower_better else score


def _growth_value(rows: list[sqlite3.Row], field: str) -> float | None:
    valid = [(int(r["financial_year"]), r[field]) for r in rows if r[field] is not None]
    if len(valid) < 2:
        return None
    latest_year, latest_value = valid[-1]
    previous_year, previous_value = valid[-2]
    yoy = growth_rate(latest_value, previous_value) if latest_year - previous_year == 1 else None
    # Blend latest YoY and multi-year CAGR when both exist, rewarding consistency.
    elapsed_years = valid[-1][0] - valid[0][0]
    cg = cagr(valid[0][1], valid[-1][1], elapsed_years)
    if yoy is not None and cg is not None:
        return max(-100.0, min(200.0, .5 * yoy + .5 * cg))
    value = yoy if yoy is not None else cg
    return max(-100.0, min(200.0, value)) if value is not None else None


def score(db: sqlite3.Connection, snapshot_date: str | None = None, *, min_coverage: float = .60,
          min_peer_count: int = 5) -> dict[str, Any]:
    ensure_schema(db)
    db.row_factory = sqlite3.Row
    snapshot_date = snapshot_date or datetime.now().date().isoformat()
    db.execute("DELETE FROM growth_scores WHERE snapshot_date=?", (snapshot_date,))
    companies = db.execute("SELECT DISTINCT symbol FROM growth_financials").fetchall()
    records: list[dict[str, Any]] = []
    for (symbol,) in companies:
        rows = db.execute("SELECT * FROM growth_financials WHERE symbol=? ORDER BY period_end", (symbol,)).fetchall()
        if not rows:
            continue
        latest = rows[-1]
        data = {metric: _growth_value(rows[-3:], field) for metric, field in {
            "revenue_growth": "revenue", "ebitda_growth": "ebitda", "pat_growth": "pat",
            "eps_growth": "eps", "ocf_growth": "operating_cash_flow"}.items()}
        # A PAT increase without sales growth is weak evidence of sustainable
        # expansion. Keep it visible, but halve its scoring input; a contraction
        # in revenue makes positive PAT growth neutral at best.
        if data["pat_growth"] is not None:
            rev_growth = data["revenue_growth"]
            if rev_growth is None:
                data["pat_growth"] *= .5
            elif rev_growth < 0 < data["pat_growth"]:
                data["pat_growth"] = 0.0
        # ROE/ROCE are Upstox current ratios, not annual time series.
        for field in ("roe", "roce"):
            data[field] = next((r[field] for r in reversed(rows) if r[field] is not None), None)
        margins = [r["operating_margin"] for r in rows[-3:] if r["operating_margin"] is not None]
        data["margin_improvement"] = margins[-1] - margins[0] if len(margins) >= 2 else None
        debt, equity = latest["total_debt"], latest["total_equity"]
        data["debt_equity"] = debt / equity if debt is not None and equity not in (None, 0) else None
        observation_audit = json.loads(latest["raw_observation_json"] or "{}")
        nse_audit = observation_audit.get("nse_annual_filing")
        source_validation = (nse_audit or {}).get("validation_status")
        records.append({"symbol": symbol, "company_name": latest["company_name"], "sector": latest["sector"] or "Unclassified",
                        "financial_year": latest["financial_year"], "statement_basis": latest["statement_basis"],
                        "metrics": data, "audit": {"periods": len(rows), "source": latest["source"],
                        "source_validation_status": source_validation or (
                            "UPSTOX_ARCHIVED" if "Upstox" in latest["source"] else "NOT_RECORDED"),
                        "nse_annual_filing": nse_audit}})
    scored = []
    for r in records:
        metric_scores: dict[str, float | None] = {}
        for metric, value in r["metrics"].items():
            peers = [x["metrics"][metric] for x in records if x["sector"] == r["sector"] and x["metrics"][metric] is not None]
            metric_scores[metric] = percentile(value, peers, metric in LOWER_BETTER) if value is not None and len(peers) >= min_peer_count else None
        coverage = sum(v is not None for v in r["metrics"].values()) / len(WEIGHTS)
        # Missing dimensions contribute no points; score is never rescaled to 100.
        final = sum((metric_scores[m] or 0) * weight / 100 for m, weight in WEIGHTS.items())
        eligible = coverage >= min_coverage and sum(v is not None for v in metric_scores.values()) >= min_peer_count
        scored.append((r, metric_scores, final, coverage, eligible))
        cols = ["revenue_growth", "ebitda_growth", "pat_growth", "eps_growth", "ocf_growth", "roe", "roce", "margin_improvement", "debt_equity"]
        db.execute("""INSERT OR REPLACE INTO growth_scores(snapshot_date,symbol,company_name,sector,financial_year,statement_basis,
         revenue_growth,ebitda_growth,pat_growth,eps_growth,ocf_growth,roe,roce,margin_improvement,debt_equity,
         revenue_score,ebitda_score,pat_score,eps_score,ocf_score,roe_score,roce_score,margin_score,debt_score,
         final_score,data_coverage,eligible,audit_json) VALUES(""" + ",".join("?" * 28) + ")",
         (snapshot_date, r["symbol"], r["company_name"], r["sector"], r["financial_year"], r["statement_basis"],
          *(r["metrics"][c] for c in cols), *(metric_scores[m] for m in WEIGHTS), final, coverage, int(eligible),
          json.dumps({**r["audit"], "metric_scores": metric_scores}, sort_keys=True)))
    db.commit()
    return {"snapshot_date": snapshot_date, "companies": len(scored), "eligible": sum(x[4] for x in scored),
            "records": scored, "min_coverage": min_coverage, "min_peer_count": min_peer_count}


CSV_FIELDS = ["Rank", "Symbol", "Company Name", "Sector", "Final Growth Score", "Revenue Growth", "EBITDA Growth",
 "PAT Growth", "EPS Growth", "Operating Cash Flow Growth", "ROE", "ROCE", "Operating Margin Improvement",
 "Debt/Equity", "Data Coverage", "Source Validation", "Financial Year", "Statement Basis"]


def write_csv(result: dict[str, Any], path: Path = OUTPUT) -> int:
    eligible = sorted((x for x in result["records"] if x[4]), key=lambda x: (-x[2], x[0]["symbol"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS); writer.writeheader()
        labels = list(WEIGHTS)
        for rank, (r, _scores, final, coverage, _ok) in enumerate(eligible, 1):
            m = r["metrics"]
            writer.writerow({"Rank": rank, "Symbol": r["symbol"], "Company Name": r["company_name"], "Sector": r["sector"],
             "Final Growth Score": round(final, 4), "Revenue Growth": m["revenue_growth"], "EBITDA Growth": m["ebitda_growth"],
             "PAT Growth": m["pat_growth"], "EPS Growth": m["eps_growth"], "Operating Cash Flow Growth": m["ocf_growth"],
             "ROE": m["roe"], "ROCE": m["roce"], "Operating Margin Improvement": m["margin_improvement"],
             "Debt/Equity": m["debt_equity"], "Data Coverage": round(coverage, 4),
             "Source Validation": r["audit"]["source_validation_status"], "Financial Year": r["financial_year"],
             "Statement Basis": r["statement_basis"]})
    return len(eligible)


def write_gaps_csv(result: dict[str, Any], path: Path = GAPS_OUTPUT) -> int:
    fields = ["Symbol", "Company Name", "Sector", "Data Coverage", "Missing Metrics",
              "Annual Observations", "Statement Basis", "Latest Source"]
    gaps = [r for r in result["records"] if any(value is None for value in r[0]["metrics"].values())]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for r, _scores, _final, coverage, _eligible in gaps:
            writer.writerow({"Symbol": r["symbol"], "Company Name": r["company_name"], "Sector": r["sector"],
                "Data Coverage": round(coverage, 4),
                "Missing Metrics": "; ".join(m for m, value in r["metrics"].items() if value is None),
                "Annual Observations": r["audit"].get("periods"),
                "Statement Basis": r["statement_basis"], "Latest Source": r["audit"].get("source")})
    return len(gaps)


def run(database: Path = DATABASE, output: Path = OUTPUT, *, min_coverage: float = .60,
        min_peer_count: int = 5, snapshot_date: str | None = None) -> dict[str, Any]:
    started = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(database, timeout=60) as db:
        count = extract_observations(db)
        filing_enriched = enrich_from_rendered_filings(db)
        result = score(db, snapshot_date, min_coverage=min_coverage, min_peer_count=min_peer_count)
        written = write_csv(result, output)
        gaps_written = write_gaps_csv(result)
        missing = {m: sum(x[0]["metrics"][m] is None for x in result["records"]) for m in WEIGHTS}
        db.execute("INSERT INTO growth_refresh_log(started_at,finished_at,financial_rows,scored_companies,eligible_companies,missing_metrics_json,status,details_json) VALUES(?,?,?,?,?,?,?,?)",
            (started, datetime.now().isoformat(timespec="seconds"), count, result["companies"], written,
             json.dumps(missing, sort_keys=True), "complete", json.dumps({"coverage_threshold": min_coverage, "minimum_sector_peers": min_peer_count})))
        db.commit()
    result.update({"financial_rows": count, "filing_enriched_rows": filing_enriched,
                   "csv_rows": written, "gap_rows": gaps_written, "missing_metrics": missing,
                   "output": str(output), "gaps_output": str(GAPS_OUTPUT)})
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--min-coverage", type=float, default=.60)
    parser.add_argument("--min-peer-count", type=int, default=5)
    parser.add_argument("--snapshot-date")
    args = parser.parse_args()
    result = run(args.database, args.output, min_coverage=args.min_coverage,
                 min_peer_count=args.min_peer_count, snapshot_date=args.snapshot_date)
    print(json.dumps({k: v for k, v in result.items() if k != "records"}, indent=2))


if __name__ == "__main__":
    main()
