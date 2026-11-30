"""Build an input-only inventory from staged NSE filings, Upstox, and prices.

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

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "nse_stock_prices.sqlite3"

FIELDS = (
    "pe", "pb", "ev_ebitda", "roe", "roce", "earnings_growth",
    "latest_net_income", "previous_net_income", "latest_operating_cash_flow",
    "latest_capex", "market_price", "shares_outstanding", "market_cap",
    "total_debt", "total_equity", "cash_and_equivalents", "nse_ocf_lakh",
    "nse_capex_lakh", "nse_debt_lakh", "nse_equity_lakh", "nse_cash_lakh",
    "nse_shares_approx", "nse_market_cap_crore_approx", "free_cash_flow", "debt_equity",
    "ppe_disposal_proceeds", "other_bank_balances", "lease_liabilities",
    "lease_liability_payments", "free_cash_flow_after_ppe_disposals",
    "enterprise_value_crore_approx",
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


def _normalized_financials(filing: sqlite3.Row | None, candidates: dict[str, Any],
                           upstox: sqlite3.Row | None) -> tuple[dict[str, Any], list[str]]:
    """Normalize available money inputs to INR crore without mixing periods."""
    raw = candidates.get("raw_inputs", {})
    nse_scale = filing["source_scale"] if filing else None
    nse_period = filing["period_end"] if filing else None
    nse_basis = filing["consolidation"] if filing else None
    filing_metadata = candidates.get("filing_metadata", {})
    try:
        up_raw = json.loads(upstox["raw_payload_json"] or "{}") if upstox else {}
    except (TypeError, json.JSONDecodeError):
        up_raw = {}

    up_fields: dict[str, tuple[str, str]] = {
        "operating_cash_flow": ("latest_operating_cash_flow", "cash_flow"),
        "capex": ("latest_capex", "cash_flow"),
        "total_debt": ("total_debt", "balance_sheet"),
        "total_equity": ("total_equity", "balance_sheet"),
        "cash": ("cash_and_equivalents", "balance_sheet"),
        "latest_net_income": ("latest_net_income", "income_statement"),
        "previous_net_income": ("previous_net_income", "income_statement"),
        "ppe_disposal_proceeds": ("", "cash_flow"),
        "other_bank_balances": ("", "balance_sheet"),
        "lease_liabilities": ("", "balance_sheet"),
        "lease_liability_payments": ("", "cash_flow"),
    }
    result: dict[str, Any] = {
        "currency": "INR", "money_unit": "crore",
        "statement_basis": nse_basis,
        "period_end": nse_period,
        "audit_status_ytd": filing_metadata.get("audit_status_ytd"),
        "reporting_quarter": filing_metadata.get("reporting_quarter"),
        "flow_period_type": "YTD_FROM_FY_START" if filing_metadata.get("flow_period_start") else None,
        "flow_period_start": filing_metadata.get("flow_period_start"),
        "amounts_crore": {}, "field_sources": {},
        "share_count_approx": candidates.get("shares_approx"),
    }
    missing: list[str] = []
    nse_keys = {"operating_cash_flow": "operating_cash_flow", "capex": "capex_ppe",
                "ppe_disposal_proceeds": "ppe_disposal_proceeds",
                "total_equity": "total_equity", "cash": "cash",
                "other_bank_balances": "other_bank_balances",
                "lease_liabilities": "lease_liabilities",
                "lease_liability_payments": "lease_liability_payments"}
    for field in ("operating_cash_flow", "capex", "total_debt", "total_equity", "cash",
                  "latest_net_income", "previous_net_income", "ppe_disposal_proceeds",
                  "other_bank_balances", "lease_liabilities", "lease_liability_payments"):
        nse_value = None
        if field in nse_keys:
            nse_value, _ = _to_crore(raw.get(nse_keys[field]), nse_scale)
        elif field == "total_debt":
            nse_value, _ = _to_crore(candidates.get("total_debt"), nse_scale)
        up_column, section = up_fields[field]
        up_value = upstox[up_column] if upstox and up_column and up_column in upstox.keys() else None
        up_section = up_raw.get(section) if isinstance(up_raw, dict) else None
        up_scale = up_section.get("units_in") if isinstance(up_section, dict) else None
        up_crore, up_factor = _to_crore(up_value, up_scale)
        nse_date = _period_date(nse_period)
        up_period_text = upstox["period_end"] if upstox else None
        if isinstance(up_section, dict):
            periods = [point.get("period") for line in up_section.get("full_statement", [])
                       if isinstance(line, dict) for point in line.get("history", [])
                       if isinstance(point, dict) and point.get("period")]
            parsed_periods = [(_period_date(value), value) for value in periods]
            parsed_periods = [(parsed, original) for parsed, original in parsed_periods if parsed]
            if parsed_periods:
                up_period_text = max(parsed_periods)[1]
        up_date = _period_date(up_period_text)
        # Balance-sheet fields take the newest explicitly dated balance-sheet
        # period. Flow fields use the latest filing candidate, preserving its
        # YTD basis instead of combining it with an annual Upstox value.
        use_nse = nse_value is not None and (
            up_crore is None or nse_date is None or up_date is None or nse_date >= up_date
        )
        if use_nse:
            result["amounts_crore"][field] = nse_value
            _, factor = _to_crore(raw.get(nse_keys[field]) if field in nse_keys
                                  else candidates.get("total_debt"), nse_scale)
            result["field_sources"][field] = {
                "source": "NSE rendered filing", "period_end": nse_period,
                "statement_basis": nse_basis, "source_scale": nse_scale,
                "conversion_factor_to_crore": factor,
                "flow_period_type": "YTD_FROM_FY_START" if field in {"operating_cash_flow", "capex"} else None,
            }
        elif up_crore is not None:
            result["amounts_crore"][field] = up_crore
            result["field_sources"][field] = {
                "source": "Upstox", "period_end": up_period_text,
                "statement_basis": (up_section.get("type") if isinstance(up_section, dict) else None),
                "source_scale": up_scale, "conversion_factor_to_crore": up_factor,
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
        result["ratios_candidate"] = {"debt_equity": debt / equity}
    else:
        result["ratios_candidate"] = {"debt_equity": None}
        missing.append("debt_equity_same_period")
    return result, missing


def _latest_upstox(db: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {row["symbol"]: row for row in db.execute("""
        SELECT h.* FROM upstox_fundamentals_history h
        JOIN (SELECT symbol,MAX(snapshot_date) d FROM upstox_fundamentals_history GROUP BY symbol) x
          ON x.symbol=h.symbol AND x.d=h.snapshot_date
    """)}


def _latest_nse(db: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {row["symbol"]: row for row in db.execute("""
        SELECT f.* FROM value_rendered_filing_imports f
        JOIN (SELECT symbol,MAX(period_end) d FROM value_rendered_filing_imports
              WHERE status='PARSED' GROUP BY symbol) x
          ON x.symbol=f.symbol AND x.d=f.period_end
        WHERE f.status='PARSED'
    """)}


def rebuild_inventory(db: sqlite3.Connection) -> int:
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    now = datetime.now(timezone.utc).isoformat()
    nse, upstox = _latest_nse(db), _latest_upstox(db)
    prices = {r["symbol"]: r for r in db.execute("""
        SELECT p.symbol,p.trade_date,p.close FROM daily_prices p
        JOIN (SELECT symbol,MAX(trade_date) d FROM daily_prices WHERE close IS NOT NULL GROUP BY symbol) x
          ON x.symbol=p.symbol AND x.d=p.trade_date WHERE p.close IS NOT NULL
    """)}
    symbols = {r[0] for r in db.execute("SELECT symbol FROM value_stock_universe WHERE active=1")}
    symbols.update(nse); symbols.update(upstox); symbols.update(prices)
    db.execute("DELETE FROM value_metric_input_inventory")
    for symbol in sorted(symbols):
        filing, u, price = nse.get(symbol), upstox.get(symbol), prices.get(symbol)
        candidates = json.loads(filing["candidates_json"] or "{}") if filing else {}
        raw = candidates.get("raw_inputs", {})
        normalized, normalization_missing = _normalized_financials(filing, candidates, u)
        inputs: dict[str, Any] = {field: (u[field] if u and field in u.keys() else None)
                                  for field in FIELDS[:16]}
        inputs.update({
            "nse_ocf_lakh": raw.get("operating_cash_flow"),
            "nse_capex_lakh": raw.get("capex_ppe"),
            "nse_debt_lakh": candidates.get("total_debt"),
            "nse_equity_lakh": raw.get("total_equity"),
            "nse_cash_lakh": raw.get("cash"),
            "nse_shares_approx": candidates.get("shares_approx"),
            "nse_market_cap_crore_approx": candidates.get("market_cap_crore_approx"),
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
        inputs["ppe_disposal_proceeds"] = amounts["ppe_disposal_proceeds"]
        inputs["other_bank_balances"] = amounts["other_bank_balances"]
        inputs["lease_liabilities"] = amounts["lease_liabilities"]
        inputs["lease_liability_payments"] = amounts["lease_liability_payments"]
        inputs["free_cash_flow_after_ppe_disposals"] = amounts["free_cash_flow_after_ppe_disposals"]
        # NSE paid-up share capital is reported in lakhs. Dividing it by the
        # face value gives an approximate share count; market cap is then
        # estimated from that count and the Momentum close (₹ crore).
        estimated_shares = candidates.get("shares_approx")
        shares_source = "Upstox" if inputs["shares_outstanding"] is not None else None
        if estimated_shares is not None:
            try:
                inputs["shares_outstanding"] = float(estimated_shares)
                shares_source = "NSE paid-up share capital ÷ face value (approximate)"
            except (TypeError, ValueError):
                pass
        market_cap_source = "Upstox" if inputs["market_cap"] is not None else None
        if inputs["shares_outstanding"] is not None and price:
            # Rupees -> crore: divide by 10,000,000.
            inputs["market_cap"] = float(inputs["shares_outstanding"]) * float(price["close"]) / 10_000_000
            market_cap_source = "approximate shares × Momentum close; ₹ crore"
        enterprise_value = None
        if (inputs["market_cap"] is not None and inputs["total_debt"] is not None
                and inputs["cash_and_equivalents"] is not None):
            enterprise_value = (float(inputs["market_cap"]) + float(inputs["total_debt"])
                                - float(inputs["cash_and_equivalents"]))
        inputs["enterprise_value_crore_approx"] = enterprise_value
        sources = {
            "upstox": {"snapshot_date": u["snapshot_date"], "period_end": u["period_end"]} if u else None,
            "nse": {"filing_key": filing["filing_key"], "period_end": filing["period_end"],
                    "filing_date": filing["filing_date"], "scale": filing["source_scale"],
                    "shares_approx_method": "paid-up share capital ÷ face value",
                    "audit_status_ytd": normalized.get("audit_status_ytd"),
                    "reporting_quarter": normalized.get("reporting_quarter")} if filing else None,
            "normalized_financials": normalized.get("field_sources"),
            "momentum": {"trade_date": price["trade_date"]} if price else None,
            "shares_outstanding": {"source": shares_source, "approximate": shares_source is not None and shares_source.startswith("NSE")},
            "market_cap": {"source": market_cap_source, "unit": "₹ crore",
                           "approximate": market_cap_source is not None and market_cap_source.startswith("approximate")},
            "enterprise_value": {"formula": "approximate market cap + borrowings - cash equivalents",
                                 "unit": "₹ crore", "other_bank_balances_deducted": False,
                                 "lease_liabilities_included": False},
        }
        missing = [key for key, value in inputs.items() if value is None]
        populated = len(inputs) - len(missing)
        db.execute("""INSERT INTO value_metric_input_inventory(
            symbol,nse_filing_key,nse_period_end,nse_filing_date,nse_consolidation,nse_scale,nse_status,
            upstox_snapshot_date,upstox_period_end,momentum_price_date,momentum_close,
            inputs_json,sources_json,missing_inputs_json,populated_input_count,field_count,
            inventory_status,built_at,normalized_financials_json,normalization_missing_json,normalization_version
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            symbol,
            filing["filing_key"] if filing else None,
            filing["period_end"] if filing else None,
            filing["filing_date"] if filing else None,
            filing["consolidation"] if filing else None,
            filing["source_scale"] if filing else None,
            filing["status"] if filing else None,
            u["snapshot_date"] if u else None,
            u["period_end"] if u else None,
            price["trade_date"] if price else None,
            price["close"] if price else None,
            json.dumps(inputs, separators=(",", ":")),
            json.dumps(sources, separators=(",", ":")),
            json.dumps(missing, separators=(",", ":")),
            populated, len(inputs), "INPUTS_ONLY", now,
            json.dumps(normalized, separators=(",", ":")),
            json.dumps(normalization_missing, separators=(",", ":")),
            "nse-upstox-crore-v2",
        ))
    db.commit()
    return len(symbols)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=60) as db:
        count = rebuild_inventory(db)
        print(f"Input-only inventory refreshed: {count} symbols; no scores or ranks written.")


if __name__ == "__main__":
    main()
