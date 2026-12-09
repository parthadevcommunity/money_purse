"""Build an input-only inventory from staged NSE filings and market prices.

This deliberately does not calculate or publish scores. Each source retains its
own reporting/snapshot date, and absent inputs stay NULL with a missing-field
list for review.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from market_analytics.value.rendered_filing_ingest import _candidate_rows_from_extracted

from market_analytics import PROJECT_ROOT
from market_analytics.financial_metrics import (
    average_equity,
    calculate_debt_equity,
    calculate_growth_rate,
    calculate_roce,
    calculate_roe,
)

ROOT = PROJECT_ROOT
DATABASE = ROOT / "nse_stock_prices.sqlite3"

FIELDS = (
    "pe", "pb", "ev_ebitda", "roa", "roe", "roce", "earnings_growth",
    "latest_net_income", "previous_net_income", "latest_operating_cash_flow",
    "latest_capex", "market_price", "shares_outstanding", "market_cap",
    "total_debt", "total_equity", "cash_and_equivalents", "nse_ocf_lakh",
    "nse_capex_lakh", "nse_debt_lakh", "nse_equity_lakh", "nse_cash_lakh",
    "nse_shares_approx", "free_cash_flow", "debt_equity",
    "ppe_disposal_proceeds", "other_bank_balances", "lease_liabilities",
    "lease_liability_payments", "free_cash_flow_after_ppe_disposals",
    "enterprise_value_crore_approx", "fcf_before_asset_sales", "fcf_after_asset_sales",
    "enterprise_value_excluding_leases_crore_approx", "enterprise_value_including_leases_crore_approx",
    "shares_outstanding_approx_crore", "ttm_operating_cash_flow", "ttm_capex",
    "ttm_fcf_before_asset_sales", "ttm_ppe_sale_proceeds", "ttm_fcf_after_asset_sales",
    "operating_cash_flow", "capex", "borrowings", "equity", "cash_equivalents",
    "gross_debt_equity", "enterprise_value",
    "fcf_yield", "ocf_ev_yield", "fcf_yield_ttm_pct", "ocf_ev_yield_ttm_pct",
    "fcf_yield_filing_period_pct", "ocf_ev_yield_filing_period_pct",
)


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS value_metric_input_inventory (
        symbol TEXT PRIMARY KEY,
        nse_filing_key TEXT, nse_period_end TEXT, nse_filing_date TEXT,
        nse_consolidation TEXT, nse_scale TEXT, nse_status TEXT,
        upstox_snapshot_date TEXT, upstox_period_end TEXT,
        momentum_price_date TEXT, momentum_close REAL,
        inputs_json TEXT NOT NULL, sources_json TEXT NOT NULL,
        missing_inputs_json TEXT NOT NULL,
        populated_input_count INTEGER NOT NULL,
        field_count INTEGER NOT NULL,
        inventory_status TEXT NOT NULL DEFAULT 'INPUTS_ONLY',
        built_at TEXT NOT NULL
    )""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(value_metric_input_inventory)")}
    for name, kind in (("normalized_financials_json", "TEXT"),
                       ("normalization_missing_json", "TEXT"),
                       ("normalization_version", "TEXT")):
        if name not in columns:
            db.execute(f"ALTER TABLE value_metric_input_inventory ADD COLUMN {name} {kind}")
    db.execute("""CREATE TABLE IF NOT EXISTS value_external_financial_facts (
        symbol TEXT NOT NULL, period_end TEXT NOT NULL, metric TEXT NOT NULL,
        value REAL NOT NULL, currency TEXT NOT NULL, source_scale TEXT NOT NULL,
        statement_basis TEXT NOT NULL, audit_status TEXT, source_url TEXT NOT NULL,
        source_label TEXT NOT NULL, raw_values_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'STAGED', recorded_at TEXT NOT NULL,
        PRIMARY KEY(symbol,period_end,metric,source_url)
    )""")


def _period_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        pass
    for fmt in ("%b %Y", "%B %Y"):
        try:
            parsed = datetime.strptime(value.strip(), fmt)
            return date(parsed.year, parsed.month, 1).isoformat()
        except ValueError:
            continue
    return None


def _to_crore(value: Any, scale: str | None) -> tuple[float | None, float | None]:
    """Return (INR crore, conversion factor), only for explicit known scales."""
    if value is None or not scale:
        return None, None
    normalized = re.sub(r"[^A-Z]", "", scale.upper())
    factors = {"INR": 1 / 10_000_000, "RUPEES": 1 / 10_000_000,
               "THOUSANDINR": 1 / 10_000, "THOUSANDRUPEES": 1 / 10_000,
               "LAKH": 1 / 100, "LAKHS": 1 / 100, "LAKHINR": 1 / 100,
               "CRORE": 1.0, "CRORES": 1.0, "CROREINR": 1.0}
    factor = factors.get(normalized)
    if factor is None:
        return None, None
    return float(value) * factor, factor


def _upstox_history(statement: Any, label: str) -> list[tuple[str, float]]:
    """Return one Upstox statement line, newest annual period first."""
    if not isinstance(statement, dict):
        return []
    for item in statement.get("full_statement", []):
        if not isinstance(item, dict) or str(item.get("particular", "")).strip().casefold() != label.casefold():
            continue
        values = []
        for point in item.get("history", []):
            try:
                value = float(point["value"])
            except (KeyError, TypeError, ValueError):
                continue
            values.append((str(point.get("period", "")), value))
        def period_order(item: tuple[str, float]) -> tuple[int, int]:
            period = item[0].strip()
            year_match = re.search(r"(?:19|20)\d{2}", period)
            if not year_match:
                return (0, 0)
            year = int(year_match.group())
            month_match = re.search(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", period, re.I)
            month = ("jan feb mar apr may jun jul aug sep oct nov dec".split().index(
                month_match.group(1)[:3].casefold()) + 1) if month_match else 12
            return year, month

        return sorted(values, key=period_order, reverse=True)
    return []


def _same_period_share_count(db: sqlite3.Connection, symbol: str,
                             period_end: str | None,
                             selected_filing_key: str | None,
                             selected_basis: str | None) -> dict[str, Any] | None:
    """Find an approximate issuer share count in another parsed filing basis.

    Paid-up share capital and face value describe the listed issuer's shares,
    so an exact-period standalone filing can safely supply shares when the
    selected consolidated filing omitted or zeroed those issuer-level fields.
    No older period is used, and the source scale/currency must be explicit.
    """
    if not period_end:
        return None
    records = db.execute("""SELECT filing_key,consolidation,source_currency,source_scale,candidates_json
        FROM value_rendered_filing_imports
        WHERE symbol=? AND period_end=? AND status='PARSED'
          AND filing_key<>COALESCE(?, '')
        ORDER BY CASE WHEN consolidation='Standalone' THEN 0 ELSE 1 END,
                 filing_date DESC""", (symbol, period_end, selected_filing_key)).fetchall()
    for record in records:
        if (selected_basis and record["consolidation"]
                and str(record["consolidation"]).casefold() == selected_basis.casefold()):
            continue
        if str(record["source_currency"] or "").strip().upper() not in {
            "INR", "RUPEES", "INDIAN RUPEE",
        }:
            continue
        try:
            candidates = json.loads(record["candidates_json"] or "{}")
            raw = candidates.get("raw_inputs", {})
            paid_up = float(raw.get("paid_up_share_capital"))
            face_value = float(raw.get("face_value"))
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        capital_crore, _ = _to_crore(paid_up, record["source_scale"])
        if capital_crore is None or capital_crore <= 0 or face_value <= 0:
            continue
        shares = capital_crore * 10_000_000 / face_value
        if not (shares > 0 and shares < 1_000_000_000_000):
            continue
        return {
            "shares": shares,
            "source": {
                "filing_key": record["filing_key"],
                "period_end": period_end,
                "statement_basis": record["consolidation"],
                "source_currency": record["source_currency"],
                "source_scale": record["source_scale"],
                "paid_up_share_capital": paid_up,
                "face_value_rupees": face_value,
                "method": "same-period paid-up share capital converted to INR ÷ face value",
                "status": "APPROXIMATE_UNVERIFIED",
            },
        }
    return None


def _normalized_financials(filing: sqlite3.Row | None,
                           candidates: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Normalize available money inputs to INR crore without mixing periods."""
    raw = candidates.get("raw_inputs", {})
    nse_scale = filing["source_scale"] if filing else None
    nse_period = filing["period_end"] if filing else None
    nse_basis = filing["consolidation"] if filing else None
    filing_metadata = candidates.get("filing_metadata", {})
    result: dict[str, Any] = {
        "currency": "INR", "money_unit": "crore",
        "currency_unit": "INR_CRORE",
        "statement_basis": nse_basis,
        "period_end": nse_period,
        "audit_status_ytd": filing_metadata.get("audit_status_ytd"),
        "reporting_quarter": filing_metadata.get("reporting_quarter"),
        "flow_period_type": "YTD_FROM_FY_START" if filing_metadata.get("flow_period_start") else None,
        "flow_period_start": filing_metadata.get("flow_period_start"),
        "amounts_crore": {}, "field_sources": {},
        "equity_includes_nci": candidates.get("equity_includes_nci"),
        "share_count_approx": candidates.get("shares_approx"),
        "score_status": "NOT_SCORED", "verification_status": "STAGED",
    }
    if nse_period and filing_metadata.get("flow_period_start"):
        end = date.fromisoformat(nse_period[:10])
        if end.month == 9 and filing_metadata["flow_period_start"] == f"{end.year}-04-01":
            result["reporting_period"] = f"H1_FY{(end.year + 1) % 100:02d}"
        else:
            result["reporting_period"] = f"YTD_FY{(end.year + (end.month >= 4)) % 100:02d}"
    missing: list[str] = []
    nse_keys = {"operating_cash_flow": "operating_cash_flow", "capex": "capex_ppe",
                "ppe_disposal_proceeds": "ppe_disposal_proceeds",
                "total_equity": "total_equity", "cash": "cash",
                "other_bank_balances": "other_bank_balances",
                "lease_liabilities": "lease_liabilities",
                "lease_liability_payments": "lease_liability_payments"}
    candidate_raw = candidates.get("raw_inputs", {})
    candidate_normalized = candidates.get("normalized_inputs_crore", {})
    candidate_names = {"operating_cash_flow": "operating_cash_flow", "capex": "capex",
                       "total_debt": "total_debt", "total_equity": "total_equity",
                       "cash": "cash", "ppe_disposal_proceeds": "ppe_disposal_proceeds",
                       "other_bank_balances": "other_bank_balances",
                       "lease_liabilities": "lease_liabilities",
                       "lease_liability_payments": "lease_liability_payments"}
    for field in ("operating_cash_flow", "capex", "total_debt", "total_equity", "cash",
                  "latest_net_income", "previous_net_income", "ppe_disposal_proceeds",
                  "other_bank_balances", "lease_liabilities", "lease_liability_payments"):
        nse_value = None
        if field in candidate_names and candidate_normalized.get(candidate_names[field]) is not None:
            try:
                nse_value = float(candidate_normalized[candidate_names[field]])
            except (TypeError, ValueError):
                nse_value = None
        elif field in nse_keys:
            if (filing and str(filing["source_currency"] or "").upper() in {"INR", "RUPEES", "INDIAN RUPEE"}):
                nse_value, _ = _to_crore(raw.get(nse_keys[field]), nse_scale)
        elif field == "total_debt":
            if (filing and str(filing["source_currency"] or "").upper() in {"INR", "RUPEES", "INDIAN RUPEE"}):
                nse_value, _ = _to_crore(candidates.get("total_debt"), nse_scale)
        if nse_value is not None:
            result["amounts_crore"][field] = nse_value
            _, factor = _to_crore(raw.get(nse_keys[field]) if field in nse_keys
                                  else candidates.get("total_debt"), nse_scale)
            result["field_sources"][field] = {
                "source": "NSE rendered filing", "period_end": nse_period,
                "statement_basis": nse_basis, "source_scale": nse_scale,
                "conversion_factor_to_crore": factor,
                "raw_value": raw.get(nse_keys.get(field, "")) if field in nse_keys else candidates.get("total_debt"),
                "flow_period_type": "YTD_FROM_FY_START" if field in {"operating_cash_flow", "capex"} else None,
            }
        else:
            result["amounts_crore"][field] = None
            missing.append(field)

    ocf = result["amounts_crore"]["operating_cash_flow"]
    capex = result["amounts_crore"]["capex"]
    ocf_source = result["field_sources"].get("operating_cash_flow", {})
    capex_source = result["field_sources"].get("capex", {})
    if (ocf is not None and capex is not None
            and ocf_source.get("period_end") == capex_source.get("period_end")
            and ocf_source.get("source") == capex_source.get("source")
            and ocf_source.get("statement_basis") == capex_source.get("statement_basis")):
        result["amounts_crore"]["free_cash_flow"] = ocf - capex
        result["field_sources"]["free_cash_flow"] = {
            "derived_from": ["operating_cash_flow", "capex"],
            "period_end": ocf_source.get("period_end"),
            "statement_basis": ocf_source.get("statement_basis"),
            "flow_period_type": ocf_source.get("flow_period_type", "YTD_FROM_FY_START"),
        }
    else:
        result["amounts_crore"]["free_cash_flow"] = None
        missing.append("free_cash_flow_same_period")
    proceeds = result["amounts_crore"]["ppe_disposal_proceeds"]
    proceeds_source = result["field_sources"].get("ppe_disposal_proceeds", {})
    same_period = (
        ocf_source.get("period_end") == capex_source.get("period_end") == proceeds_source.get("period_end")
        and ocf_source.get("source") == capex_source.get("source") == proceeds_source.get("source")
        and ocf_source.get("statement_basis") == capex_source.get("statement_basis") == proceeds_source.get("statement_basis")
    )
    if ocf is not None and capex is not None and proceeds is not None and same_period:
        result["amounts_crore"]["free_cash_flow_after_ppe_disposals"] = ocf - capex + proceeds
        result["field_sources"]["free_cash_flow_after_ppe_disposals"] = {
            "derived_from": ["operating_cash_flow", "capex", "ppe_disposal_proceeds"],
            "period_end": ocf_source.get("period_end"),
            "statement_basis": ocf_source.get("statement_basis"),
            "flow_period_type": ocf_source.get("flow_period_type"),
        }
    else:
        result["amounts_crore"]["free_cash_flow_after_ppe_disposals"] = None
        missing.append("free_cash_flow_after_ppe_disposals_same_period")
    debt, equity = result["amounts_crore"]["total_debt"], result["amounts_crore"]["total_equity"]
    debt_source, equity_source = result["field_sources"].get("total_debt", {}), result["field_sources"].get("total_equity", {})
    if (debt is not None and equity and debt_source.get("period_end") == equity_source.get("period_end")
            and debt_source.get("statement_basis") == equity_source.get("statement_basis")):
        result["ratios_candidate"] = {"debt_equity": calculate_debt_equity(debt, equity)}
    else:
        result["ratios_candidate"] = {"debt_equity": None}
        missing.append("debt_equity_same_period")
    return result, missing


def _latest_nse(db: sqlite3.Connection, only_symbols: set[str] | None = None
               ) -> tuple[dict[str, sqlite3.Row], dict[str, dict[str, str]]]:
    candidates_by_symbol: dict[str, list[sqlite3.Row]] = {}
    rows = db.execute("""
        SELECT f.* FROM value_rendered_filing_imports f
        JOIN (SELECT symbol,MAX(period_end) d FROM value_rendered_filing_imports
              WHERE status='PARSED' GROUP BY symbol) x
          ON x.symbol=f.symbol AND x.d=f.period_end
        WHERE f.status='PARSED'
        ORDER BY CASE lower(f.consolidation) WHEN 'consolidated' THEN 0 ELSE 1 END,
                 f.filing_date DESC
    """).fetchall()
    for row in rows:
        if only_symbols is not None and row["symbol"] not in only_symbols:
            continue
        candidates_by_symbol.setdefault(row["symbol"], []).append(row)

    selected: dict[str, sqlite3.Row] = {}
    selection_notes: dict[str, dict[str, str]] = {}
    for symbol, candidates in candidates_by_symbol.items():
        preferred = candidates[0]
        chosen = preferred
        preferred_flow, _ = _ttm_cash_flows(db, symbol, preferred)
        preferred_income, _ = _ttm_income_statement(db, symbol, preferred)
        preferred_complete = (str(preferred_flow.get("status", "")).startswith("AVAILABLE")
                              and preferred_income.get("status") == "AVAILABLE")
        note = ("PREFERRED_BASIS_COMPLETE_TTM" if preferred_complete
                else "PREFERRED_BASIS_RETAINED_NO_COMPLETE_ALTERNATIVE")
        if not preferred_complete:
            for alternative in candidates[1:]:
                alternative_flow, _ = _ttm_cash_flows(db, symbol, alternative)
                alternative_income, _ = _ttm_income_statement(db, symbol, alternative)
                if (str(alternative_flow.get("status", "")).startswith("AVAILABLE")
                        and alternative_income.get("status") == "AVAILABLE"):
                    chosen = alternative
                    note = "ALTERNATE_BASIS_COMPLETE_TTM"
                    break
        selected[symbol] = chosen
        selection_notes[symbol] = {
            "preferred_basis": str(preferred["consolidation"] or ""),
            "selected_basis": str(chosen["consolidation"] or ""),
            "selection_reason": note,
        }
    return selected, selection_notes


def _ttm_cash_flows(db: sqlite3.Connection, symbol: str, current_filing: sqlite3.Row | None
                    ) -> tuple[dict[str, Any], list[str]]:
    """Build TTM flows as FY + current YTD - prior-year matching YTD."""
    empty = {"period_end": None, "amounts_crore": {}, "field_sources": {}, "status": "MISSING"}
    missing = ["ttm_operating_cash_flow", "ttm_capex", "ttm_fcf_before_asset_sales"]
    if not current_filing or not current_filing["period_end"]:
        return empty, missing
    end = date.fromisoformat(current_filing["period_end"][:10])
    if end.month == 3 and end.day == 31:
        candidates = json.loads(current_filing["candidates_json"] or "{}")
        metadata = candidates.get("filing_metadata", {})
        scale = current_filing["source_scale"] or metadata.get("scale")
        currency = current_filing["source_currency"] or metadata.get("currency")
        expected_start = date(end.year - 1, 4, 1).isoformat()
        if scale not in {"LAKHS", "CRORE", "CRORES", "THOUSANDINR", "INR"}:
            return empty, missing + [f"{end.isoformat()}_flow_unit_unknown"]
        if str(currency or "").upper() not in {"INR", "RUPEES", "INDIAN RUPEE"}:
            return empty, missing + [f"{end.isoformat()}_flow_currency_unknown"]
        if metadata.get("flow_period_start") != expected_start:
            return empty, missing + [f"{end.isoformat()}_flow_start_mismatch"]
        if (metadata.get("audit_status_ytd") or "").casefold() != "audited":
            return empty, missing + ["ttm_fy_not_audited"]
        normalized = candidates.get("normalized_inputs_crore", {})
        ocf, capex = normalized.get("operating_cash_flow"), normalized.get("capex")
        if ocf is None or capex is None:
            return empty, missing + [f"{end.isoformat()}_flow_candidate_missing"]
        try:
            ocf, capex = float(ocf), float(capex)
            proceeds = normalized.get("ppe_disposal_proceeds")
            proceeds = float(proceeds) if proceeds is not None else None
        except (TypeError, ValueError):
            return empty, missing + [f"{end.isoformat()}_flow_candidate_missing"]
        period_data = {
            "filing_key": current_filing["filing_key"], "period_end": end.isoformat(),
            "statement_basis": current_filing["consolidation"], "source_scale": scale,
            "flow_period_start": metadata["flow_period_start"], "currency": currency,
            "audit_status_ytd": metadata.get("audit_status_ytd"),
            "cash_flow_definition": candidates.get("cash_flow_definition", "net_operating_cash_flow_minus_capex"),
            "capex_definition": candidates.get("capex_definition"),
            "operating_cash_flow": ocf, "capex": capex, "ppe_sale_proceeds": proceeds,
        }
        return {
            "period_start": expected_start, "period_end": end.isoformat(),
            "currency": "INR", "money_unit": "crore",
            "statement_basis": current_filing["consolidation"],
            "status": "AVAILABLE_NOT_INDEPENDENTLY_VERIFIED",
            "amounts_crore": {
                "operating_cash_flow": ocf, "capex": capex,
                "fcf_before_asset_sales": ocf - capex,
                "ppe_sale_proceeds": proceeds,
                "fcf_after_asset_sales": ocf - capex + proceeds if proceeds is not None else None,
            },
            "formula": "reported audited full-year filing",
            "source_periods": {end.isoformat(): period_data},
        }, []
    if end.month not in {6, 9, 12}:
        return empty, missing
    annual_end = date(end.year, 3, 31).isoformat()
    prior_ytd_end = date(end.year - 1, end.month, end.day).isoformat()
    wanted = {end.isoformat(), annual_end, prior_ytd_end}
    records = db.execute("""SELECT filing_key,period_end,consolidation,source_scale,candidates_json
        FROM value_rendered_filing_imports WHERE symbol=? AND status='PARSED'
          AND period_end IN (?,?,?) ORDER BY filing_date DESC""",
        (symbol, *sorted(wanted))).fetchall()
    by_period: dict[str, sqlite3.Row] = {}
    current_basis = current_filing["consolidation"]
    for record in records:
        if record["consolidation"] == current_basis:
            by_period.setdefault(record["period_end"], record)
    if set(by_period) != wanted:
        return empty, missing
    ordered_periods = [annual_end, prior_ytd_end, end.isoformat()]
    data: dict[str, dict[str, Any]] = {}
    expected_starts = {annual_end: date(end.year - 1, 4, 1).isoformat(),
                       prior_ytd_end: date(end.year - 1, 4, 1).isoformat(),
                       end.isoformat(): date(end.year, 4, 1).isoformat()}
    definitions: dict[str, Any] = {}
    for period in ordered_periods:
        filing_key, period_end, basis, scale, text = by_period[period]
        candidates = json.loads(text or "{}")
        metadata = candidates.get("filing_metadata", {})
        if scale not in {"LAKHS", "CRORE", "CRORES", "THOUSANDINR", "INR"}:
            return empty, missing + [f"{period}_flow_unit_unknown"]
        period_currency = metadata.get("currency")
        if str(period_currency or "").upper() not in {"INR", "RUPEES", "INDIAN RUPEE"}:
            return empty, missing + [f"{period}_flow_currency_unknown"]
        expected_start = expected_starts[period]
        if metadata.get("flow_period_start") != expected_start:
            return empty, missing + [f"{period}_flow_start_mismatch"]
        raw = candidates.get("raw_inputs", {})
        normalized = candidates.get("normalized_inputs_crore", {})
        definitions[period] = candidates.get("capex_definition")
        converted = {}
        for key, source_key in (("operating_cash_flow", "operating_cash_flow"),
                                ("capex", "capex"),
                                ("ppe_sale_proceeds", "ppe_disposal_proceeds")):
            if normalized.get(source_key) is not None:
                converted[key] = float(normalized[source_key])
            else:
                raw_key = {"operating_cash_flow": "operating_cash_flow",
                           "capex": "capex_ppe", "ppe_sale_proceeds": "ppe_disposal_proceeds"}[key]
                converted[key], _ = _to_crore(raw.get(raw_key), scale)
        if converted["operating_cash_flow"] is None or converted["capex"] is None:
            return empty, missing + [f"{period}_flow_candidate_missing"]
        # TTM only depends on the OCF and CapEx facts and their definitions.
        # Missing lease or other balance-sheet fields must not block valid TTM.
        for fact_key in ("operating_cash_flow", "capex"):
            if normalized.get(fact_key) is None:
                return empty, missing + [f"{period}_{fact_key}_not_normalized"]
        data[period] = {"filing_key": filing_key, "period_end": period_end,
                        "statement_basis": basis, "source_scale": scale,
                        "flow_period_start": metadata["flow_period_start"],
                        "currency": period_currency,
                        "audit_status_ytd": metadata.get("audit_status_ytd"),
                        "cash_flow_definition": candidates.get("cash_flow_definition", "net_operating_cash_flow_minus_capex"),
                        "capex_definition": definitions[period],
                        "capex_components_positive": candidates.get("capex_components_positive", {}),
                        **converted}

    if (data[annual_end]["audit_status_ytd"] or "").casefold() != "audited":
        return empty, missing + ["ttm_fy_not_audited"]
    ytd_audit_statuses = [
        (data[p]["audit_status_ytd"] or "").casefold()
        for p in (prior_ytd_end, end.isoformat())
    ]
    if any(status not in {"audited", "unaudited"} for status in ytd_audit_statuses):
        return empty, missing + ["ttm_ytd_audit_status_unknown"]

    if len({data[p]["statement_basis"] for p in ordered_periods}) != 1:
        return empty, missing + ["ttm_basis_mismatch"]
    if len({data[p]["currency"] for p in ordered_periods}) != 1:
        return empty, missing + ["ttm_currency_mismatch"]
    capex_reconciliation: dict[str, Any] = {}
    if len({str(data[p]["capex_definition"]) for p in ordered_periods}) != 1:
        components_by_period = {p: data[p]["capex_components_positive"] for p in ordered_periods}
        component_names = set().union(*(set(items) for items in components_by_period.values()))
        if not component_names:
            return empty, missing + ["ttm_capex_definition_mismatch"]
        for component in component_names:
            values = [components_by_period[p].get(component) for p in ordered_periods]
            observed: list[float] = []
            for value in values:
                if value is None:
                    continue
                try:
                    observed.append(float(value))
                except (TypeError, ValueError):
                    return empty, missing + ["ttm_capex_definition_mismatch"]
            if not observed:
                continue
            missing_periods = [p for p, value in zip(ordered_periods, values) if value is None]
            if missing_periods and (not observed or any(value != 0 for value in observed)):
                return empty, missing + ["ttm_capex_definition_mismatch"]
            if missing_periods:
                capex_reconciliation[component] = {
                    "missing_periods_treated_as_zero": missing_periods,
                    "basis": "component was explicitly zero in the other required periods",
                }
    if len({data[p]["cash_flow_definition"] for p in ordered_periods}) != 1:
        return empty, missing + ["ttm_cash_flow_definition_mismatch"]

    def ttm(field: str) -> float:
        return data[annual_end][field] + data[end.isoformat()][field] - data[prior_ytd_end][field]

    ttm_ocf = ttm("operating_cash_flow")
    ttm_capex = ttm("capex")
    sales_values = [data[p]["ppe_sale_proceeds"] for p in ordered_periods]
    ttm_sales = (ttm("ppe_sale_proceeds") if all(value is not None for value in sales_values)
                 else None)
    result = {
        "period_start": date(end.year - 1, end.month, end.day).isoformat(),
        "period_end": end.isoformat(), "currency": "INR", "money_unit": "crore",
        "statement_basis": current_basis,
        "status": "AVAILABLE_NOT_INDEPENDENTLY_VERIFIED",
        "amounts_crore": {
            "operating_cash_flow": ttm_ocf, "capex": ttm_capex,
            "fcf_before_asset_sales": ttm_ocf - ttm_capex,
            "ppe_sale_proceeds": ttm_sales,
            "fcf_after_asset_sales": ttm_ocf - ttm_capex + ttm_sales if ttm_sales is not None else None,
        },
        "formula": "FY ended before current YTD + current YTD - matching prior-year YTD",
        "source_periods": data,
        "capex_component_reconciliation": capex_reconciliation,
        "audit_status_comparison": {
            "periods": {p: data[p]["audit_status_ytd"] for p in ordered_periods},
            "consistent": len({str(data[p]["audit_status_ytd"]).casefold() for p in ordered_periods}) == 1,
        },
        "lineage": {period: {"filing_key": data[period]["filing_key"],
                             "period_end": data[period]["period_end"],
                             "source_scale": data[period]["source_scale"],
                             "audit_status": data[period]["audit_status_ytd"]}
                    for period in ordered_periods},
    }
    return result, []


def _income_fact(rows: list[dict[str, Any]], aliases: tuple[str, ...], context: str,
                 preferred_section_terms: tuple[str, ...] = ()) -> float | None:
    for alias in aliases:
        matches: list[tuple[str, float]] = []
        for row in rows:
            label = re.sub(r"[^a-z0-9]", "", str(row.get("label", "")).casefold())
            if label != alias:
                continue
            for index, raw in enumerate(row.get("numeric_values", [])):
                contexts = row.get("column_contexts", [])
                if index >= len(contexts) or contexts[index] != context or raw is None:
                    continue
                try:
                    matches.append((str(row.get("section", "")).casefold(), float(raw)))
                except (TypeError, ValueError):
                    continue
        for term in preferred_section_terms:
            preferred = {value for section, value in matches if term.casefold() in section}
            if preferred:
                return next(iter(preferred)) if len(preferred) == 1 else None
        values = {value for _, value in matches}
        if values:
            return next(iter(values)) if len(values) == 1 else None
    return None


def _ttm_income_statement(db: sqlite3.Connection, symbol: str,
                          current_filing: sqlite3.Row | None) -> tuple[dict[str, Any], list[str]]:
    """Derive TTM income statement inputs from aligned NSE filings only."""
    empty = {"status": "MISSING_INPUTS", "amounts_crore": {}, "source_periods": {}}
    if not current_filing:
        return empty, ["nse_income_filing_missing"]
    end = date.fromisoformat(current_filing["period_end"][:10])
    if end.month == 3:
        wanted = {end.isoformat()}
        contexts = {end.isoformat(): "fy"}
        starts: dict[str, str] = {}
    elif end.month in {6, 9, 12}:
        annual_end = date(end.year, 3, 31).isoformat()
        prior_ytd = date(end.year - 1, end.month, end.day).isoformat()
        wanted = {end.isoformat(), annual_end, prior_ytd}
        contexts = {end.isoformat(): "current_ytd", annual_end: "fy", prior_ytd: "current_ytd"}
        starts = {end.isoformat(): date(end.year, 4, 1).isoformat(),
                  annual_end: date(end.year - 1, 4, 1).isoformat(),
                  prior_ytd: date(end.year - 1, 4, 1).isoformat()}
    else:
        return empty, ["nse_income_period_unsupported"]
    placeholders = ",".join("?" for _ in wanted)
    records = db.execute(f"""SELECT filing_key,period_end,filing_date,consolidation,
            source_currency,source_scale,candidates_json,rows_json
        FROM value_rendered_filing_imports WHERE symbol=? AND status='PARSED'
          AND period_end IN ({placeholders}) ORDER BY filing_date DESC""",
        (symbol, *sorted(wanted))).fetchall()
    by_period: dict[str, sqlite3.Row] = {}
    for record in records:
        if record["consolidation"] == current_filing["consolidation"]:
            by_period.setdefault(record["period_end"], record)
    if set(by_period) != wanted:
        return empty, ["nse_income_ttm_periods_incomplete"]

    aliases = {
        "net_income": ("totalprofitlossforperiod", "netprofitlossfortheperiodfromcontinuingoperations",
                       "profitaftertax", "netprofitaftertax"),
        "pbt": ("totalprofitbeforetax", "profitbeforetax"),
        "finance_cost": ("financecosts", "financecost"),
        "depreciation": ("depreciationdepletionandamortisationexpense",
                         "depreciationandamortisationexpense", "depreciationamortisationexpense"),
    }
    facts: dict[str, dict[str, Any]] = {}
    for period, record in by_period.items():
        candidates = json.loads(record["candidates_json"] or "{}")
        rows = json.loads(record["rows_json"] or "[]")
        _candidate_rows_from_extracted(rows, period)
        metadata = candidates.get("filing_metadata", {})
        scale = record["source_scale"] or metadata.get("scale")
        currency = record["source_currency"] or metadata.get("currency")
        if scale not in {"LAKHS", "CRORE", "CRORES", "THOUSANDINR", "INR"}:
            return empty, [f"{period}_income_unit_unknown"]
        if str(currency or "").upper() not in {"INR", "RUPEES", "INDIAN RUPEE"}:
            return empty, [f"{period}_income_currency_unknown"]
        if starts and metadata.get("flow_period_start") != starts[period]:
            return empty, [f"{period}_income_flow_start_mismatch"]
        context = contexts[period]
        values: dict[str, Any] = {}
        for name, labels in aliases.items():
            preferred_sections = ("financial results",) if name == "pbt" else ()
            raw_value = _income_fact(rows, labels, context, preferred_sections)
            values[name], _ = _to_crore(raw_value, scale)
        values.update({"scale": scale, "currency": currency,
                       "audit_status": metadata.get("audit_status_ytd"),
                       "flow_period_start": metadata.get("flow_period_start"),
                       "filing_key": record["filing_key"]})
        facts[period] = values

    if end.month == 3:
        values = {key: facts[end.isoformat()][key]
                  for key in ("net_income", "pbt", "finance_cost", "depreciation")}
        ttm_start = date(end.year - 1, 4, 1).isoformat()
    else:
        annual_end = date(end.year, 3, 31).isoformat()
        prior_ytd = date(end.year - 1, end.month, end.day).isoformat()
        annual, current, previous = facts[annual_end], facts[end.isoformat()], facts[prior_ytd]
        if (annual["audit_status"] or "").casefold() != "audited":
            return empty, ["nse_income_fy_not_audited"]
        if any((facts[p]["audit_status"] or "").casefold() != "unaudited"
               for p in (end.isoformat(), prior_ytd)):
            return empty, ["nse_income_ytd_audit_status_mismatch"]
        if len({annual["scale"], current["scale"], previous["scale"]}) != 1:
            return empty, ["nse_income_scale_mismatch"]
        values = {}
        for key in ("net_income", "pbt", "finance_cost", "depreciation"):
            pieces = (annual[key], current[key], previous[key])
            values[key] = pieces[0] + pieces[1] - pieces[2] if all(v is not None for v in pieces) else None
        ttm_start = date(end.year - 1, end.month, end.day).isoformat()
    missing = [key for key, value in values.items() if value is None]
    result = {"status": "AVAILABLE" if not missing else "MISSING_INPUTS",
              "period_start": ttm_start, "period_end": end.isoformat(),
              "statement_basis": current_filing["consolidation"], "currency": "INR",
              "money_unit": "crore", "amounts_crore": values, "source_periods": facts,
              "formula": "FY + current YTD - matching prior-year YTD" if end.month != 3 else "reported audited FY"}
    return result, [f"nse_income_{key}_missing" for key in missing]


def _annual_net_income_history(db: sqlite3.Connection, symbol: str, basis: str | None
                              ) -> tuple[list[dict[str, Any]], list[str]]:
    records = db.execute("""SELECT filing_key,period_end,filing_date,consolidation,
            source_currency,source_scale,candidates_json,rows_json
        FROM value_rendered_filing_imports WHERE symbol=? AND status='PARSED'
          AND period_end LIKE '%-03-31' ORDER BY period_end DESC,filing_date DESC""",
        (symbol,)).fetchall()
    annual: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in records:
        if record["consolidation"] != basis or record["period_end"] in seen:
            continue
        seen.add(record["period_end"])
        candidates = json.loads(record["candidates_json"] or "{}")
        rows = json.loads(record["rows_json"] or "[]")
        _candidate_rows_from_extracted(rows, record["period_end"])
        metadata = candidates.get("filing_metadata", {})
        scale = record["source_scale"] or metadata.get("scale")
        currency = record["source_currency"] or metadata.get("currency")
        raw = _income_fact(rows, ("totalprofitlossforperiod", "netprofitlossfortheperiodfromcontinuingoperations",
                                  "profitaftertax", "netprofitaftertax"), "fy")
        value, _ = _to_crore(raw, scale)
        annual.append({"period_end": record["period_end"], "value_crore": value,
                       "scale": scale, "currency": currency,
                       "audit_status": metadata.get("audit_status_ytd"),
                       "filing_key": record["filing_key"]})
        if len(annual) == 2:
            break
    missing = []
    if len(annual) < 2:
        missing.append("two_nse_annual_pat_periods_missing")
    elif any(item["value_crore"] is None for item in annual):
        missing.append("nse_annual_pat_scale_or_fact_missing")
    elif len({item["currency"] for item in annual}) != 1:
        missing.append("nse_annual_pat_currency_mismatch")
    return annual, missing


def _nse_balance_facts_for_period(db: sqlite3.Connection, symbol: str,
                                  filing: sqlite3.Row | None,
                                  period_end: str | None) -> dict[str, float | None]:
    if not filing or not period_end:
        return {}
    record = db.execute("""SELECT source_currency,source_scale,candidates_json,rows_json
        FROM value_rendered_filing_imports WHERE symbol=? AND period_end=? AND consolidation=?
          AND status='PARSED' ORDER BY filing_date DESC LIMIT 1""",
        (symbol, period_end, filing["consolidation"])).fetchone()
    if not record:
        return {}
    candidates = json.loads(record["candidates_json"] or "{}")
    rows = json.loads(record["rows_json"] or "[]")
    _candidate_rows_from_extracted(rows, period_end)
    scale = record["source_scale"] or candidates.get("filing_metadata", {}).get("scale")
    currency = record["source_currency"] or candidates.get("filing_metadata", {}).get("currency")
    if str(currency or "").strip().upper() not in {"INR", "RUPEES", "INDIAN RUPEE"}:
        return {}
    return {
        "total_assets": _to_crore(_income_fact(rows, ("totalassets",), "current_balance"), scale)[0],
        "owner_equity": _to_crore(_income_fact(rows, ("totalequityattributabletoownersofparent",
                                                        "equityattributabletoownersofparent"),
                                                "current_balance"), scale)[0],
    }


CASH_FLOW_YIELD_FIELDS = (
    ("fcf_yield", "fcf_yield_ttm_pct", "fcf_yield_filing_period_pct"),
    ("ocf_ev_yield", "ocf_ev_yield_ttm_pct", "ocf_ev_yield_filing_period_pct"),
)


def _select_cash_flow_yields(inputs: dict[str, Any], metric_sources: dict[str, Any],
                             yield_candidates: dict[str, Any]) -> dict[str, Any]:
    """Select TTM yields, falling back to aligned filing-period yields.

    TTM remains the preferred basis. The filing-period fallback is used only
    when the corresponding TTM value is unavailable, and the selected basis is
    recorded in both the inputs and the ranking source metadata for audit.
    """
    selected: dict[str, Any] = {}
    for field, ttm_field, filing_field in CASH_FLOW_YIELD_FIELDS:
        ttm_value = inputs.get(ttm_field)
        filing_value = inputs.get(filing_field)
        if ttm_value is not None:
            inputs[field] = ttm_value
            basis = "TTM"
            source = metric_sources.setdefault(ttm_field, {})
            source["selected_cash_flow_basis"] = "TTM"
            source["selected_value"] = ttm_value
        elif filing_value is not None:
            inputs[field] = filing_value
            basis = "FILING_PERIOD"
            candidate = yield_candidates.get(filing_field, {})
            metric_sources[ttm_field] = {
                "source": "NSE filing-period fallback (TTM unavailable)",
                "cash_flow_basis": "FILING_PERIOD",
                "selected_cash_flow_basis": "FILING_PERIOD",
                "period_end": candidate.get("period_end"),
                "statement_basis": candidate.get("statement_basis"),
                "formula": candidate.get("formula"),
                "selected_value": filing_value,
                "filing_period_value": filing_value,
                "ttm_value": None,
            }
        else:
            inputs[field] = None
            basis = None
        selected[field] = {
            "basis": basis,
            "selected_value": inputs.get(field),
            "ttm_value": ttm_value,
            "filing_period_value": filing_value,
        }
    return selected


def rebuild_inventory(db: sqlite3.Connection, only_symbols: set[str] | None = None,
                      price_date: str | None = None) -> int:
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    now = datetime.now(timezone.utc).isoformat()
    nse, basis_selection = _latest_nse(db, only_symbols)
    price_filter = "AND trade_date <= ?" if price_date else ""
    price_params = (price_date,) if price_date else ()
    prices = {r["symbol"]: r for r in db.execute(f"""
        SELECT p.symbol,p.trade_date,p.close FROM daily_prices p
        JOIN (SELECT symbol,MAX(trade_date) d FROM daily_prices
              WHERE close IS NOT NULL {price_filter} GROUP BY symbol) x
          ON x.symbol=p.symbol AND x.d=p.trade_date WHERE p.close IS NOT NULL
    """, price_params)}
    symbols = {r[0] for r in db.execute("SELECT symbol FROM value_stock_universe WHERE active=1")}
    symbols.update(nse); symbols.update(prices)
    if only_symbols:
        symbols &= {symbol.upper() for symbol in only_symbols}
    else:
        db.execute("DELETE FROM value_metric_input_inventory")
    ordered_symbols = sorted(symbols)
    for index, symbol in enumerate(ordered_symbols, 1):
        filing, price = nse.get(symbol), prices.get(symbol)
        candidates = json.loads(filing["candidates_json"] or "{}") if filing else {}
        raw = candidates.get("raw_inputs", {})
        normalized, normalization_missing = _normalized_financials(filing, candidates)
        normalized["filing_basis_selection"] = basis_selection.get(symbol)
        external = db.execute("""SELECT value,currency,source_scale,statement_basis,audit_status,
                    source_url,source_label,raw_values_json FROM value_external_financial_facts
            WHERE symbol=? AND period_end=? AND metric='lease_liabilities' AND status='STAGED'
            ORDER BY recorded_at DESC LIMIT 1""",
            (symbol, filing["period_end"] if filing else None)).fetchone()
        if external and filing and external["statement_basis"].casefold() == str(filing["consolidation"]).casefold():
            lease_crore, factor = _to_crore(external["value"], external["source_scale"])
            if lease_crore is not None:
                normalized["amounts_crore"]["lease_liabilities"] = lease_crore
                normalized["field_sources"]["lease_liabilities"] = {
                    "source": "NSE-filed financial results PDF", "source_url": external["source_url"],
                    "source_label": external["source_label"], "period_end": filing["period_end"],
                    "statement_basis": external["statement_basis"], "audit_status": external["audit_status"],
                    "source_scale": external["source_scale"],
                    "conversion_factor_to_crore": factor,
                    "raw_values": json.loads(external["raw_values_json"]),
                }
                normalization_missing = [item for item in normalization_missing if item != "lease_liabilities"]
        ttm, ttm_missing = _ttm_cash_flows(db, symbol, filing)
        normalized["ttm"] = ttm
        normalization_missing.extend(ttm_missing)
        ttm_income, ttm_income_missing = _ttm_income_statement(db, symbol, filing)
        normalized["ttm_income_statement"] = ttm_income
        normalization_missing.extend(ttm_income_missing)
        annual_net_income, annual_net_income_missing = _annual_net_income_history(
            db, symbol, filing["consolidation"] if filing else None)
        normalized["annual_net_income_history"] = annual_net_income
        normalization_missing = [item for item in normalization_missing
                                 if item not in {"latest_net_income", "previous_net_income"}]
        normalization_missing.extend(annual_net_income_missing)
        # Ranking inputs must be derived from exchange filings and price rows.
        # Upstox history remains archived in its own table but is not a fallback.
        inputs: dict[str, Any] = {field: None for field in FIELDS}
        inputs.update({
            "nse_ocf_lakh": raw.get("operating_cash_flow"),
            "nse_capex_lakh": raw.get("capex_ppe"),
            "nse_debt_lakh": candidates.get("total_debt"),
            "nse_equity_lakh": raw.get("total_equity"),
            "nse_cash_lakh": raw.get("cash"),
            "nse_shares_approx": candidates.get("shares_approx"),
        })
        if price:
            inputs["market_price"] = price["close"]
        amounts = normalized["amounts_crore"]
        inputs["latest_operating_cash_flow"] = amounts["operating_cash_flow"]
        inputs["latest_capex"] = amounts["capex"]
        inputs["total_debt"] = amounts["total_debt"]
        inputs["total_equity"] = amounts["total_equity"]
        inputs["cash_and_equivalents"] = amounts["cash"]
        inputs["latest_net_income"] = amounts["latest_net_income"]
        inputs["previous_net_income"] = amounts["previous_net_income"]
        inputs["free_cash_flow"] = amounts["free_cash_flow"]
        inputs["debt_equity"] = normalized["ratios_candidate"]["debt_equity"]
        inputs["operating_cash_flow"] = amounts["operating_cash_flow"]
        inputs["capex"] = amounts["capex"]
        inputs["borrowings"] = amounts["total_debt"]
        inputs["equity"] = amounts["total_equity"]
        inputs["cash_equivalents"] = amounts["cash"]
        inputs["gross_debt_equity"] = normalized["ratios_candidate"]["debt_equity"]
        inputs["fcf_before_asset_sales"] = amounts["free_cash_flow"]
        inputs["fcf_after_asset_sales"] = amounts["free_cash_flow_after_ppe_disposals"]
        inputs["ppe_disposal_proceeds"] = amounts["ppe_disposal_proceeds"]
        inputs["other_bank_balances"] = amounts["other_bank_balances"]
        inputs["lease_liabilities"] = amounts["lease_liabilities"]
        inputs["lease_liability_payments"] = amounts["lease_liability_payments"]
        inputs["free_cash_flow_after_ppe_disposals"] = amounts["free_cash_flow_after_ppe_disposals"]
        # NSE paid-up share capital is reported in lakhs. Dividing it by the
        # face value gives an approximate share count; market cap is then
        # estimated from that count and the Momentum close (₹ crore).
        estimated_shares = candidates.get("shares_approx")
        share_count_fallback = None
        try:
            if estimated_shares is not None and float(estimated_shares) <= 0:
                estimated_shares = None
        except (TypeError, ValueError):
            estimated_shares = None
        if estimated_shares is None and filing:
            share_count_fallback = _same_period_share_count(
                db, symbol, filing["period_end"], filing["filing_key"], filing["consolidation"],
            )
            if share_count_fallback:
                estimated_shares = share_count_fallback["shares"]
                normalized["share_count"] = share_count_fallback["source"]
        normalized["share_count_approx"] = estimated_shares
        inputs["nse_shares_approx"] = estimated_shares
        shares_source = None
        share_fact = db.execute("""SELECT value,source_url,source_label,raw_values_json,recorded_at
            FROM value_external_financial_facts
            WHERE symbol=? AND period_end=? AND metric='shares_outstanding' AND status='VERIFIED'
            ORDER BY recorded_at DESC LIMIT 1""",
            (symbol, filing["period_end"] if filing else None)).fetchone()
        if share_fact:
            inputs["shares_outstanding"] = float(share_fact["value"])
            shares_source = "NSE shareholding / corporate presentation (verified exact count)"
            normalized["share_count"] = {
                "value": int(share_fact["value"]), "status": "VERIFIED",
                "source_url": share_fact["source_url"], "source_label": share_fact["source_label"],
                "verification_date": share_fact["recorded_at"],
                "raw_values": json.loads(share_fact["raw_values_json"]),
            }
        elif estimated_shares is not None:
            try:
                inputs["shares_outstanding"] = float(estimated_shares)
                shares_source = (
                    "NSE same-period alternate-basis paid-up share capital ÷ face value (approximate)"
                    if share_count_fallback else
                    "NSE paid-up share capital ÷ face value (approximate)"
                )
            except (TypeError, ValueError):
                pass
        inputs["shares_outstanding_approx_crore"] = (
            float(inputs["shares_outstanding"]) / 10_000_000
            if inputs["shares_outstanding"] is not None else None
        )
        market_cap_source = None
        if inputs["shares_outstanding"] is not None and price:
            # Rupees -> crore: divide by 10,000,000.
            inputs["market_cap"] = float(inputs["shares_outstanding"]) * float(price["close"]) / 10_000_000
            market_cap_source = ("verified shares × Momentum close; ₹ crore"
                                 if share_fact else "approximate shares × Momentum close; ₹ crore")
        enterprise_value = None
        if (inputs["market_cap"] is not None and inputs["total_debt"] is not None
                and inputs["cash_and_equivalents"] is not None):
            enterprise_value = (float(inputs["market_cap"]) + float(inputs["total_debt"])
                                - float(inputs["cash_and_equivalents"]))
        inputs["enterprise_value_crore_approx"] = enterprise_value
        inputs["enterprise_value"] = enterprise_value
        balance_facts = _nse_balance_facts_for_period(
            db, symbol, filing, filing["period_end"] if filing else None
        )
        income_amounts = ttm_income.get("amounts_crore", {})
        ttm_pat = income_amounts.get("net_income")
        ttm_pbt = income_amounts.get("pbt")
        ttm_finance = income_amounts.get("finance_cost")
        ttm_depreciation = income_amounts.get("depreciation")
        ratio_equity = balance_facts.get("owner_equity") or inputs.get("total_equity")
        roe_opening_period_end = ttm_income.get("period_start")
        if roe_opening_period_end:
            try:
                opening_date = date.fromisoformat(roe_opening_period_end)
                if opening_date.month == 4 and opening_date.day == 1:
                    opening_date = date(opening_date.year - 1, 3, 31)
                roe_opening_period_end = opening_date.isoformat()
            except ValueError:
                roe_opening_period_end = None
        opening_balance_facts = _nse_balance_facts_for_period(
            db, symbol, filing, roe_opening_period_end
        )
        roe_average_equity = average_equity(
            opening_balance_facts.get("owner_equity"), balance_facts.get("owner_equity")
        )
        ebitda = (ttm_pbt + ttm_finance + ttm_depreciation
                  if all(value is not None for value in (ttm_pbt, ttm_finance, ttm_depreciation)) else None)
        ebit = (ttm_pbt + ttm_finance
                if ttm_pbt is not None and ttm_finance is not None else None)
        capital_employed = (ratio_equity + float(inputs["total_debt"])
                            if ratio_equity is not None and inputs["total_debt"] is not None else None)
        inputs["pe"] = (float(inputs["market_cap"]) / ttm_pat
                         if inputs["market_cap"] and ttm_pat else None)
        inputs["pb"] = (float(inputs["market_cap"]) / ratio_equity
                         if inputs["market_cap"] and ratio_equity else None)
        inputs["ev_ebitda"] = (enterprise_value / ebitda
                               if enterprise_value is not None and ebitda not in {None, 0} else None)
        inputs["roa"] = (ttm_pat / balance_facts["total_assets"] * 100
                         if ttm_pat is not None and balance_facts.get("total_assets") else None)
        inputs["roe"] = calculate_roe(ttm_pat, roe_average_equity)
        inputs["roce"] = calculate_roce(ebit, capital_employed)
        inputs["latest_net_income"] = annual_net_income[0]["value_crore"] if annual_net_income else None
        inputs["previous_net_income"] = annual_net_income[1]["value_crore"] if len(annual_net_income) > 1 else None
        inputs["earnings_growth"] = (
            calculate_growth_rate(
                annual_net_income[0]["value_crore"], annual_net_income[1]["value_crore"]
            )
            if len(annual_net_income) >= 2 else None
        )
        normalized["nse_ratio_candidates"] = {
            "pe": {"value": inputs["pe"], "formula": "approximate market cap ÷ NSE TTM profit after tax",
                   "period_end": ttm_income.get("period_end")},
            "pb": {"value": inputs["pb"], "formula": "approximate market cap ÷ latest NSE equity attributable to owners",
                   "period_end": filing["period_end"] if filing else None},
            "ev_ebitda": {"value": inputs["ev_ebitda"],
                          "formula": "NSE EV ÷ (TTM PBT + finance costs + depreciation and amortisation)",
                          "period_end": ttm_income.get("period_end")},
            "roa": {"value": inputs["roa"], "formula": "NSE TTM profit after tax ÷ latest NSE total assets × 100"},
            "roe": {
                "value": inputs["roe"],
                "formula": "NSE TTM profit after tax ÷ average opening and closing NSE equity attributable to owners × 100",
                "period_start_equity": roe_opening_period_end,
                "period_end_equity": ttm_income.get("period_end"),
                "opening_equity_crore": opening_balance_facts.get("owner_equity"),
                "closing_equity_crore": balance_facts.get("owner_equity"),
                "average_equity_crore": roe_average_equity,
            },
            "roce": {"value": inputs["roce"], "formula": "NSE TTM (PBT + finance costs) ÷ (owner equity + borrowings) × 100"},
            "earnings_growth": {"value": inputs["earnings_growth"],
                                "formula": "change in latest annual NSE PAT vs prior annual NSE PAT ÷ absolute prior PAT × 100",
                                "source_periods": annual_net_income},
        }
        lease_value = amounts.get("lease_liabilities")
        inputs["enterprise_value_excluding_leases_crore_approx"] = enterprise_value
        inputs["enterprise_value_including_leases_crore_approx"] = (
            enterprise_value + float(lease_value)
            if enterprise_value is not None and lease_value is not None else None
        )
        ttm_amounts = ttm["amounts_crore"]
        inputs["ttm_operating_cash_flow"] = ttm_amounts.get("operating_cash_flow")
        inputs["ttm_capex"] = ttm_amounts.get("capex")
        inputs["ttm_fcf_before_asset_sales"] = ttm_amounts.get("fcf_before_asset_sales")
        inputs["ttm_ppe_sale_proceeds"] = ttm_amounts.get("ppe_sale_proceeds")
        inputs["ttm_fcf_after_asset_sales"] = ttm_amounts.get("fcf_after_asset_sales")
        ttm_fcf = ttm_amounts.get("fcf_before_asset_sales")
        ttm_ocf = ttm_amounts.get("operating_cash_flow")
        inputs["fcf_yield_ttm_pct"] = (
            ttm_fcf / float(inputs["market_cap"]) * 100
            if ttm_fcf is not None and inputs["market_cap"] else None
        )
        inputs["ocf_ev_yield_ttm_pct"] = (
            ttm_ocf / enterprise_value * 100
            if ttm_ocf is not None and enterprise_value else None
        )
        field_sources = normalized.get("field_sources", {})

        def aligned_sources(*fields: str) -> bool:
            sources = [field_sources.get(field, {}) for field in fields]
            periods = {source.get("period_end") for source in sources}
            bases = {source.get("statement_basis") for source in sources}
            return (len(periods) == 1 and None not in periods
                    and len(bases) == 1 and None not in bases)

        filing_fcf = amounts.get("free_cash_flow")
        filing_ocf = amounts.get("operating_cash_flow")
        inputs["fcf_yield_filing_period_pct"] = (
            filing_fcf / float(inputs["market_cap"]) * 100
            if (filing_fcf is not None and inputs["market_cap"]
                and inputs["market_cap"] > 0
                and aligned_sources("operating_cash_flow", "capex")) else None
        )
        inputs["ocf_ev_yield_filing_period_pct"] = (
            filing_ocf / enterprise_value * 100
            if (filing_ocf is not None and enterprise_value and enterprise_value > 0
                and aligned_sources("operating_cash_flow", "total_debt", "cash")) else None
        )
        inputs["ppe_sale_proceeds"] = inputs["ppe_disposal_proceeds"]
        normalized["yield_candidates"] = {
            "fcf_yield_ttm_pct": {
                "value": inputs["fcf_yield_ttm_pct"],
                "formula": "TTM FCF before asset sales ÷ approximate market cap × 100",
                "period_end": ttm.get("period_end"),
                "status": "CANDIDATE" if inputs["fcf_yield_ttm_pct"] is not None else "MISSING_INPUTS",
            },
            "ocf_ev_yield_ttm_pct": {
                "value": inputs["ocf_ev_yield_ttm_pct"],
                "formula": "TTM OCF ÷ approximate EV using cash equivalents only × 100",
                "period_end": ttm.get("period_end"),
                "status": "CANDIDATE" if inputs["ocf_ev_yield_ttm_pct"] is not None else "MISSING_INPUTS",
            },
            "fcf_yield_filing_period_pct": {
                "value": inputs["fcf_yield_filing_period_pct"],
                "formula": "filing-period FCF before asset sales ÷ approximate market cap × 100",
                "period_end": normalized.get("period_end"),
                "statement_basis": normalized.get("statement_basis"),
                "status": "CANDIDATE" if inputs["fcf_yield_filing_period_pct"] is not None else "MISSING_INPUTS_OR_PERIOD_MISMATCH",
            },
            "ocf_ev_yield_filing_period_pct": {
                "value": inputs["ocf_ev_yield_filing_period_pct"],
                "formula": "filing-period OCF ÷ approximate EV using cash equivalents only × 100",
                "period_end": normalized.get("period_end"),
                "statement_basis": normalized.get("statement_basis"),
                "status": "CANDIDATE" if inputs["ocf_ev_yield_filing_period_pct"] is not None else "MISSING_INPUTS_OR_PERIOD_MISMATCH",
            },
        }
        from market_analytics.yahoo_fundamentals import load_latest_payload, value_candidates
        yahoo_payload = load_latest_payload(db, symbol)
        yahoo_candidate = (
            value_candidates(yahoo_payload, inputs.get("market_price"))
            if yahoo_payload else None
        )
        yahoo_metric_sources: dict[str, Any] = {}
        if yahoo_candidate:
            yahoo_values = {
                "pe": yahoo_candidate["metrics"]["pe"],
                "pb": yahoo_candidate["metrics"]["pb"],
                "ev_ebitda": yahoo_candidate["metrics"]["ev_ebitda"],
                "roa": yahoo_candidate["metrics"]["roa"],
                "roe": yahoo_candidate["metrics"]["roe"],
                "roce": yahoo_candidate["metrics"]["roce"],
                "earnings_growth": yahoo_candidate["metrics"]["earnings_growth"],
                "debt_equity": yahoo_candidate["metrics"]["debt_equity"],
                "fcf_yield_ttm_pct": yahoo_candidate["metrics"]["fcf_yield"],
                "ocf_ev_yield_ttm_pct": yahoo_candidate["metrics"]["ocf_ev_yield"],
            }
            yahoo_input_values = {
                "market_cap": yahoo_candidate["market_cap"],
                "shares_outstanding": yahoo_candidate["shares_outstanding"],
                "total_debt": yahoo_candidate["total_debt"],
                "total_equity": yahoo_candidate["total_equity"],
                "cash_and_equivalents": yahoo_candidate["cash_and_equivalents"],
                "enterprise_value": yahoo_candidate["enterprise_value"],
                "enterprise_value_crore_approx": yahoo_candidate["enterprise_value"],
                "enterprise_value_excluding_leases_crore_approx": yahoo_candidate["enterprise_value"],
                "borrowings": yahoo_candidate["total_debt"],
                "equity": yahoo_candidate["total_equity"],
                "cash_equivalents": yahoo_candidate["cash_and_equivalents"],
                "fcf_yield": yahoo_candidate["metrics"]["fcf_yield"],
                "ocf_ev_yield": yahoo_candidate["metrics"]["ocf_ev_yield"],
                "fcf_yield_ttm_pct": yahoo_candidate["metrics"]["fcf_yield"],
                "ocf_ev_yield_ttm_pct": yahoo_candidate["metrics"]["ocf_ev_yield"],
                "ttm_operating_cash_flow": yahoo_candidate["operating_cash_flow"],
                "ttm_capex": yahoo_candidate["capex"],
                "ttm_fcf_before_asset_sales": yahoo_candidate["free_cash_flow"],
            }
            for field, value in yahoo_input_values.items():
                if value is not None:
                    inputs[field] = value
            if yahoo_candidate["shares_outstanding"] is not None:
                shares_source = "Yahoo Finance reported shares outstanding"
                normalized["share_count"] = {
                    "value": yahoo_candidate["shares_outstanding"],
                    "source": "Yahoo Finance via yfinance",
                    "ticker": yahoo_candidate["source"].get("ticker"),
                    "fetched_at": yahoo_candidate["source"].get("fetched_at"),
                }
            if yahoo_candidate["market_cap"] is not None:
                market_cap_source = "Yahoo shares × Momentum close; ₹ crore"
            for field, value in yahoo_values.items():
                if value is not None:
                    inputs[field] = value
                    yahoo_metric_sources[field] = {
                        "source": "Yahoo Finance via yfinance",
                        "ticker": yahoo_candidate["source"].get("ticker"),
                        "fetched_at": yahoo_candidate["source"].get("fetched_at"),
                        "period_end": yahoo_candidate["period_end"],
                        "balance_period_end": yahoo_candidate["balance_period_end"],
                        "currency": yahoo_candidate["currency"],
                        "statement_basis": "Yahoo response does not label statement basis",
                        "formula": yahoo_candidate["metric_formulas"][field.removesuffix("_ttm_pct")]
                        if field.removesuffix("_ttm_pct") in yahoo_candidate["metric_formulas"]
                        else "Yahoo reported ratio or ratio derived from Yahoo statements",
                    }
                    if field.removesuffix("_ttm_pct") in {"fcf_yield", "ocf_ev_yield"}:
                        yahoo_metric_sources[field]["cash_flow_basis"] = yahoo_candidate[
                            "cash_flow_basis"
                        ]
                        yahoo_metric_sources[field]["period_end"] = yahoo_candidate[
                            "cash_flow_period_end"
                        ]
            if yahoo_values["debt_equity"] is not None:
                inputs["gross_debt_equity"] = yahoo_values["debt_equity"]
            if (yahoo_candidate["enterprise_value"] is not None
                    and inputs["lease_liabilities"] is not None):
                inputs["enterprise_value_including_leases_crore_approx"] = (
                    yahoo_candidate["enterprise_value"] + float(inputs["lease_liabilities"])
                )
            normalized["yahoo_fundamentals_candidates"] = yahoo_candidate
        # Metric-level precedence is Yahoo, NSE-derived, verified BSE, then Upstox.
        metric_aliases = {
            "pe": ("pe", "PE"), "pb": ("pb", "PB"), "roa": ("roa", "ROA"),
            "ev_ebitda": ("ev_ebitda", "EV_EBITDA"),
            "fcf_yield_ttm_pct": ("fcf_yield_ttm_pct", "FCF_YIELD"),
            "ocf_ev_yield_ttm_pct": ("ocf_ev_yield_ttm_pct", "OCF_EV_YIELD"),
            "roe": ("roe", "ROE"), "roce": ("roce", "ROCE"),
            "debt_equity": ("debt_equity", "DEBT_EQUITY"),
            "earnings_growth": ("earnings_growth", "EARNINGS_GROWTH"),
        }
        metric_sources: dict[str, Any] = {}
        for field, (bse_metric, _) in metric_aliases.items():
            if inputs.get(field) is not None:
                metric_sources[field] = yahoo_metric_sources.get(field, {"source": "NSE-derived"})
                continue
            bse_fact = db.execute("""SELECT value,period_end,statement_basis,source_scale,
                    audit_status,source_url,source_label,raw_values_json
                FROM value_external_financial_facts
                WHERE symbol=? AND lower(metric)=lower(?) AND status='VERIFIED'
                  AND (lower(source_url) LIKE '%bseindia.com%'
                       OR lower(source_label) LIKE '%bse%')
                ORDER BY period_end DESC,recorded_at DESC LIMIT 1""",
                (symbol, bse_metric)).fetchone()
            if bse_fact and (not price or not bse_fact["period_end"]
                             or bse_fact["period_end"] <= price["trade_date"]):
                try:
                    bse_value = float(bse_fact["value"])
                except (TypeError, ValueError):
                    bse_value = None
                if bse_value is not None:
                    inputs[field] = bse_value
                    metric_sources[field] = {
                        "source": "BSE verified staged fact",
                        "period_end": bse_fact["period_end"],
                        "statement_basis": bse_fact["statement_basis"],
                        "source_url": bse_fact["source_url"],
                        "source_label": bse_fact["source_label"],
                        "audit_status": bse_fact["audit_status"],
                        "raw_values": json.loads(bse_fact["raw_values_json"] or "{}"),
                    }
        has_upstox = db.execute("""SELECT 1 FROM sqlite_master WHERE type='table'
            AND name='upstox_fundamentals_history'""").fetchone()
        upstox_row = (db.execute("""SELECT * FROM upstox_fundamentals_history
            WHERE symbol=? ORDER BY snapshot_date DESC LIMIT 1""", (symbol,)).fetchone()
            if has_upstox else None)
        upstox_metric_sources: dict[str, Any] = {}
        upstox_endpoint_data: dict[str, Any] = {}
        upstox_financial_candidates: dict[str, Any] = {}
        if upstox_row:
            try:
                upstox_payload = json.loads(upstox_row["raw_payload_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                upstox_payload = {}
            upstox_endpoint_data = upstox_payload.get("endpoints", {})
            if not isinstance(upstox_endpoint_data, dict):
                upstox_endpoint_data = {}
            # Older archived snapshots stored only consolidated statements at
            # the top level. Keep reading them while newer snapshots carry all
            # Upstox fundamentals endpoints under `endpoints`.
            basis = (str(filing["consolidation"] or "").casefold()
                     if filing else "consolidated")
            suffix = "_standalone" if "standalone" in basis else ""
            income_key = f"income_statement{suffix}"
            balance_key = f"balance_sheet{suffix}"
            cash_key = f"cash_flow{suffix}"
            up_income = upstox_endpoint_data.get(income_key) or upstox_payload.get("income_statement")
            up_balance = upstox_endpoint_data.get(balance_key) or upstox_payload.get("balance_sheet")
            up_cash = upstox_endpoint_data.get(cash_key) or upstox_payload.get("cash_flow")
            from market_analytics.value.upstox_value_metrics import extract_inputs as extract_upstox_statement_inputs
            extracted_upstox = extract_upstox_statement_inputs({
                "balance_sheet": up_balance, "cash_flow": up_cash,
            })
            annual_pat = _upstox_history(up_income, "Profit After Tax")
            upstox_financial_candidates = {
                "statement_basis": "STANDALONE" if suffix else "CONSOLIDATED",
                "income_periods": [period for period, _ in annual_pat],
                "cash_flow_period": extracted_upstox.get("cash_period"),
                "balance_sheet_period": extracted_upstox.get("balance_period"),
                "currency_unit": "INR_CRORE",
            }
            upstox_line_values = {
                "latest_net_income": annual_pat[0][1] if annual_pat else None,
                "previous_net_income": annual_pat[1][1] if len(annual_pat) > 1 else None,
                "latest_operating_cash_flow": extracted_upstox.get("operating_cash_flow"),
                "latest_capex": extracted_upstox.get("capex"),
                "total_debt": extracted_upstox.get("total_debt"),
                "total_equity": extracted_upstox.get("total_equity"),
                "cash_and_equivalents": extracted_upstox.get("cash"),
            }
            for field, value in upstox_line_values.items():
                if inputs.get(field) is None and value is not None:
                    inputs[field] = float(value)
                    upstox_metric_sources[field] = {
                        "source": "Upstox API statement fallback",
                        "snapshot_date": upstox_row["snapshot_date"],
                        "statement_basis": upstox_financial_candidates["statement_basis"],
                        "period": (upstox_financial_candidates["income_periods"][0]
                                   if field == "latest_net_income" and upstox_financial_candidates["income_periods"]
                                   else upstox_financial_candidates["income_periods"][1]
                                   if field == "previous_net_income" and len(upstox_financial_candidates["income_periods"]) > 1
                                   else upstox_financial_candidates["cash_flow_period"]
                                   if field in {"latest_operating_cash_flow", "latest_capex"}
                                   else upstox_financial_candidates["balance_sheet_period"]),
                        "units": "INR_CRORE",
                    }
            # Derive earnings growth from the same Upstox annual PAT series so
            # the two periods share a source, basis, and units. A zero prior
            # PAT has no meaningful percentage growth denominator.
            if (inputs.get("earnings_growth") is None and len(annual_pat) >= 2
                    and annual_pat[0][1] is not None and annual_pat[1][1] not in {None, 0}):
                inputs["earnings_growth"] = (
                    (float(annual_pat[0][1]) - float(annual_pat[1][1]))
                    / abs(float(annual_pat[1][1])) * 100
                )
                upstox_metric_sources["earnings_growth"] = {
                    "source": "Upstox API annual income statement: PAT growth calculated",
                    "snapshot_date": upstox_row["snapshot_date"],
                    "statement_basis": upstox_financial_candidates["statement_basis"],
                    "periods": upstox_financial_candidates["income_periods"][:2],
                    "formula": "(latest annual PAT - prior annual PAT) / abs(prior annual PAT) * 100",
                    "units": "percent",
                }
            if inputs["free_cash_flow"] is None and inputs["latest_operating_cash_flow"] is not None and inputs["latest_capex"] is not None:
                inputs["free_cash_flow"] = inputs["latest_operating_cash_flow"] - inputs["latest_capex"]
                inputs["fcf_before_asset_sales"] = inputs["free_cash_flow"]
                upstox_metric_sources["free_cash_flow"] = {
                    "source": "Upstox API annual cash flow: operating cash flow minus CapEx",
                    "snapshot_date": upstox_row["snapshot_date"],
                    "statement_basis": upstox_financial_candidates["statement_basis"],
                    "period": upstox_financial_candidates["cash_flow_period"],
                    "units": "INR_CRORE",
                }
            if inputs["debt_equity"] is None and inputs["total_debt"] is not None and inputs["total_equity"] not in {None, 0}:
                inputs["debt_equity"] = inputs["total_debt"] / inputs["total_equity"]
                inputs["gross_debt_equity"] = inputs["debt_equity"]
                upstox_metric_sources["debt_equity"] = {
                    "source": "Upstox API balance sheet: total debt divided by total equity",
                    "snapshot_date": upstox_row["snapshot_date"],
                    "statement_basis": upstox_financial_candidates["statement_basis"],
                    "period": upstox_financial_candidates["balance_sheet_period"],
                }
            for target, fallback in (("operating_cash_flow", "latest_operating_cash_flow"),
                                     ("capex", "latest_capex"), ("borrowings", "total_debt"),
                                     ("equity", "total_equity"), ("cash_equivalents", "cash_and_equivalents")):
                if inputs[target] is None:
                    inputs[target] = inputs[fallback]
            if inputs["market_cap"] is not None and inputs["total_debt"] is not None and inputs["cash_and_equivalents"] is not None:
                inputs["enterprise_value_crore_approx"] = (
                    inputs["market_cap"] + inputs["total_debt"] - inputs["cash_and_equivalents"]
                )
                inputs["enterprise_value"] = inputs["enterprise_value_crore_approx"]
            normalized["upstox_financial_candidates"] = upstox_financial_candidates
        for field, (bse_metric, upstox_field) in metric_aliases.items():
            if inputs.get(field) is not None:
                metric_sources.setdefault(
                    field,
                    yahoo_metric_sources.get(field)
                    or upstox_metric_sources.get(field)
                    or {"source": "NSE-derived"},
                )
                continue
            if upstox_row and upstox_row[upstox_field] is not None:
                inputs[field] = float(upstox_row[upstox_field])
                metric_sources[field] = {
                    "source": "Upstox archived metric fallback",
                    "snapshot_date": upstox_row["snapshot_date"],
                    "period_end": upstox_row["period_end"],
                    "statement_basis": "CONSOLIDATED",
                }
            else:
                metric_sources[field] = {
                    "source": None,
                    "missing": "Yahoo, NSE, BSE and Upstox unavailable",
                }
        normalized["ranking_metric_sources"] = metric_sources
        normalized["selected_cash_flow_yield_basis"] = _select_cash_flow_yields(
            inputs, metric_sources, normalized["yield_candidates"]
        )
        inputs["reporting_period"] = normalized.get("reporting_period")
        inputs["financial_basis"] = normalized.get("statement_basis")
        inputs["currency_unit"] = "INR_CRORE"
        inputs["score_status"] = "NOT_SCORED"
        inputs["verification_status"] = "STAGED"
        sources = {
            "ranking_metrics": metric_sources,
            "selected_cash_flow_yield_basis": normalized["selected_cash_flow_yield_basis"],
            "yahoo": yahoo_candidate.get("source") if yahoo_candidate else None,
            "upstox": ({"snapshot_date": upstox_row["snapshot_date"],
                         "period_end": upstox_row["period_end"]} if upstox_row else None),
            "bse": "Verified BSE facts are used when staged in value_external_financial_facts",
            "nse": {"filing_key": filing["filing_key"], "period_end": filing["period_end"],
                    "filing_date": filing["filing_date"], "scale": filing["source_scale"],
                    "shares_approx_method": "paid-up share capital ÷ face value",
                    "audit_status_ytd": normalized.get("audit_status_ytd"),
                    "reporting_quarter": normalized.get("reporting_quarter")} if filing else None,
            "normalized_financials": normalized.get("field_sources"),
            "momentum": {"trade_date": price["trade_date"]} if price else None,
            "shares_outstanding": {"source": shares_source,
                                   "approximate": not bool(share_fact) and shares_source is not None and shares_source.startswith("NSE"),
                                   "verification": normalized.get("share_count")},
            "market_cap": {"source": market_cap_source, "unit": "₹ crore",
                           "approximate": market_cap_source is not None and market_cap_source.startswith("approximate")},
            "enterprise_value": {"formula_excluding_leases": "approximate market cap + borrowings - cash equivalents",
                                 "formula_including_leases": "EV excluding leases + lease liabilities",
                                 "unit": "₹ crore", "other_bank_balances_deducted": False,
                                 "lease_liabilities_included": False,
                                 "lease_inclusive_value": inputs["enterprise_value_including_leases_crore_approx"]},
        }
        price_age_days = None
        price_status = "MISSING"
        if price:
            try:
                price_age_days = (date.today() - date.fromisoformat(price["trade_date"][:10])).days
                price_status = "STALE_PRICE" if price_age_days > 7 else "AVAILABLE"
            except (TypeError, ValueError):
                price_status = "AMBIGUOUS"
        sources["momentum"] = ({"trade_date": price["trade_date"], "age_days": price_age_days,
                                "validation_status": price_status} if price else None)
        missing = [key for key, value in inputs.items() if value is None]
        populated = len(inputs) - len(missing)
        db.execute("""INSERT INTO value_metric_input_inventory(
            symbol,nse_filing_key,nse_period_end,nse_filing_date,nse_consolidation,nse_scale,nse_status,
            upstox_snapshot_date,upstox_period_end,momentum_price_date,momentum_close,
            inputs_json,sources_json,missing_inputs_json,populated_input_count,field_count,
            inventory_status,built_at,normalized_financials_json,normalization_missing_json,normalization_version
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(symbol) DO UPDATE SET
            nse_filing_key=excluded.nse_filing_key,nse_period_end=excluded.nse_period_end,
            nse_filing_date=excluded.nse_filing_date,nse_consolidation=excluded.nse_consolidation,
            nse_scale=excluded.nse_scale,nse_status=excluded.nse_status,
            upstox_snapshot_date=excluded.upstox_snapshot_date,upstox_period_end=excluded.upstox_period_end,
            momentum_price_date=excluded.momentum_price_date,momentum_close=excluded.momentum_close,
            inputs_json=excluded.inputs_json,sources_json=excluded.sources_json,
            missing_inputs_json=excluded.missing_inputs_json,populated_input_count=excluded.populated_input_count,
            field_count=excluded.field_count,inventory_status=excluded.inventory_status,built_at=excluded.built_at,
            normalized_financials_json=excluded.normalized_financials_json,
            normalization_missing_json=excluded.normalization_missing_json,
            normalization_version=excluded.normalization_version""", (
            symbol,
            filing["filing_key"] if filing else None,
            filing["period_end"] if filing else None,
            filing["filing_date"] if filing else None,
            filing["consolidation"] if filing else None,
            filing["source_scale"] if filing else None,
            filing["status"] if filing else None,
            upstox_row["snapshot_date"] if upstox_row else None,
            upstox_row["period_end"] if upstox_row else None,
            price["trade_date"] if price else None,
            price["close"] if price else None,
            json.dumps(inputs, separators=(",", ":")),
            json.dumps(sources, separators=(",", ":")),
            json.dumps(missing, separators=(",", ":")),
            populated, len(inputs), "INPUTS_ONLY", now,
            json.dumps(normalized, separators=(",", ":")),
            json.dumps(normalization_missing, separators=(",", ":")),
            "nse-derived-crore-v3",
        ))
        if index % 100 == 0 or index == len(ordered_symbols):
            print(f"NSE inventory progress: {index}/{len(ordered_symbols)} symbols.", flush=True)
    db.commit()
    return len(symbols)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--symbols", nargs="+", help="Rebuild selected symbols only, preserving other inventory rows")
    parser.add_argument("--price-date", help="Use the latest close on or before this date; defaults to the latest available")
    args = parser.parse_args()
    if args.price_date:
        date.fromisoformat(args.price_date)
    with sqlite3.connect(args.database, timeout=60) as db:
        count = rebuild_inventory(db, set(args.symbols) if args.symbols else None,
                                  price_date=args.price_date)
        print(f"Input-only inventory refreshed: {count} symbols; no scores or ranks written.")


if __name__ == "__main__":
    main()
