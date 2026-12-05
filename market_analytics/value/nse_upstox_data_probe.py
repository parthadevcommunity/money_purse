"""Read-only comparison of one stock's Upstox and NSE-derived fundamentals.

This exploratory probe compares every line item in the latest stored Upstox
fundamentals payload with line labels present in staged NSE rendered filings,
and shows the values produced by the NSE-only input inventory. It does not
write to SQLite or claim that label matches prove period/value equivalence.

Example: python3 -m market_analytics.value.nse_upstox_data_probe --symbol 20MICRONS
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from market_analytics.value.input_inventory import DATABASE


SECTION_NAMES = {
    "income_statement": "income",
    "balance_sheet": "balance",
    "cash_flow": "cash_flow",
}

ALIASES = {
    "income": {
        "revenue": {"revenue", "revenuefromoperations"},
        "otherincome": {"otherincome"},
        "totalrevenue": {"totalrevenue", "totalincome"},
        "totalexpenses": {"totalexpenses"},
        "profitbeforetax": {"profitbeforetax", "totalprofitbeforetax"},
        "tax": {"tax", "totaltaxexpenses", "incometaxexpense"},
        "profitaftertax": {"profitaftertax", "netprofitaftertax",
                           "netprofitlossfortheperiodfromcontinuingoperations",
                           "totalprofitlossforperiod", "profitlossattributabletoownersofparent"},
        "epsbasic": {"epsbasic", "basicearningspercommonshare", "basicearningslosspershare"},
        "epsdiluted": {"epsdiluted", "dilutedeearningspershare", "dilutedearningslosspershare"},
    },
    "balance": {
        "totalassets": {"totalassets"},
        "totalliabilities": {"totalliabilities", "totalequityandliabilities"},
        "currentassets": {"currentassets"},
        "noncurrentassets": {"noncurrentassets"},
        "currentliabilities": {"currentliabilities"},
        "noncurrentliabilities": {"noncurrentliabilities"},
        "equitycapital": {"equitycapital", "paidupequitysharecapital"},
        "totalequityliabilities": {"totalequityliabilities", "totalequityandliabilities"},
    },
    "cash_flow": {
        "cashflowfromoperations": {"cashflowfromoperations", "netcashflowsfromusedinoperatingactivities",
                                    "netcashflowfromoperatingactivities", "netcashgeneratedfromoperatingactivities"},
        "cashflowfrominvesting": {"cashflowfrominvesting", "netcashflowsfromusedininvestingactivities",
                                   "netcashflowfrominvestingactivities"},
        "cashflowfromfinancing": {"cashflowfromfinancing", "netcashflowsfromusedinfinancingactivities",
                                  "netcashflowfromfinancingactivities"},
        "totalcashflow": {"totalcashflow", "netincrease/decreaseincashandcashequivalents"},
        "cashstart": {"cashstartoftheyear", "cashandcashequivalentscashflowstatementatbeginningofperiod"},
        "cashend": {"cashendoftheyear", "cashandcashequivalentscashflowstatementatendofperiod"},
    },
}


def canon(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def section_for_nse(section: str) -> str | None:
    value = canon(section)
    if "cashflow" in value or "statementofcashflows" in value:
        return "cash_flow"
    if "assetandliabilit" in value or "balancesheet" in value:
        return "balance"
    if "financialresults" in value or "profitandloss" in value:
        return "income"
    return None


def target_aliases(group: str, label: str) -> set[str]:
    key = canon(label)
    if key in ALIASES.get(group, {}):
        return ALIASES[group][key]
    return {key}


def _statement_items(payload: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    output: dict[str, list[dict[str, Any]]] = {}
    for up_section, group in SECTION_NAMES.items():
        section = payload.get(up_section)
        if not isinstance(section, dict):
            output[up_section] = []
            continue
        items = []
        for item in section.get("full_statement", []):
            if not isinstance(item, dict):
                continue
            label = str(item.get("particular", "")).strip()
            history = item.get("history", [])
            if label:
                items.append({"label": label, "periods": [
                    str(point.get("period")) for point in history
                    if isinstance(point, dict) and point.get("period")
                ]})
        output[up_section] = items
    return output


def run_probe(database: Path, symbol: str) -> dict[str, Any]:
    db = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        up = db.execute("""SELECT snapshot_date,pe,pb,ev_ebitda,roe,roce,earnings_growth,
                latest_net_income,previous_net_income,latest_operating_cash_flow,period_end,raw_payload_json
            FROM upstox_fundamentals_history WHERE symbol=? ORDER BY snapshot_date DESC LIMIT 1""",
            (symbol.upper(),)).fetchone()
        if not up:
            raise RuntimeError(f"No stored Upstox fundamentals row for {symbol.upper()}")
        try:
            payload = json.loads(up["raw_payload_json"] or "{}")
        except json.JSONDecodeError as error:
            raise RuntimeError(f"Stored Upstox payload is invalid JSON: {error}") from error
        inventory = db.execute("""SELECT inputs_json,normalized_financials_json,normalization_missing_json
            FROM value_metric_input_inventory WHERE symbol=?""", (symbol.upper(),)).fetchone()
        nse_inventory_values: dict[str, Any] = {}
        nse_derivation: dict[str, Any] = {}
        nse_missing: list[str] = []
        if inventory:
            nse_inventory_values = json.loads(inventory["inputs_json"] or "{}")
            nse_derivation = json.loads(inventory["normalized_financials_json"] or "{}")
            nse_missing = json.loads(inventory["normalization_missing_json"] or "[]")

        nse_rows: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for filing in db.execute("""SELECT period_end,rows_json FROM value_rendered_filing_imports
            WHERE symbol=? AND period_end IS NOT NULL ORDER BY filing_date DESC""", (symbol.upper(),)):
            try:
                parsed = json.loads(filing["rows_json"] or "[]")
            except (TypeError, json.JSONDecodeError):
                continue
            period = str(filing["period_end"])
            for row in parsed:
                group = section_for_nse(str(row.get("section", "")))
                label = str(row.get("label", "")).strip()
                if group and label:
                    labels = nse_rows[period][group]
                    if label not in labels:
                        labels.append(label)

        items = _statement_items(payload)
        line_comparison: dict[str, list[dict[str, Any]]] = {}
        group_label_unions = {
            group: {canon(label) for by_group in nse_rows.values()
                    for label in by_group.get(group, [])}
            for group in ("income", "balance", "cash_flow")
        }
        for up_section, group in SECTION_NAMES.items():
            details = []
            for item in items[up_section]:
                aliases = target_aliases(group, item["label"])
                matches = sorted({label for period_data in nse_rows.values()
                                  for label in period_data.get(group, [])
                                  if canon(label) in aliases})
                details.append({
                    "upstox_line_item": item["label"],
                    "upstox_periods": item["periods"],
                    "nse_label_match": matches,
                    "status": "MATCHED_LABEL" if matches else "NO_LABEL_MATCH_FOUND",
                })
            line_comparison[up_section] = details

        # Upstox documents six ratios. The current loader stores five of them;
        # ROA may still be present in the untouched raw response.
        raw_ratios = payload.get("key_ratios", [])
        direct_ratios = {}
        if isinstance(raw_ratios, list):
            for ratio in raw_ratios:
                if isinstance(ratio, dict) and ratio.get("name"):
                    direct_ratios[str(ratio["name"])] = ratio.get("company_value")

        concept_presence = set()
        all_labels = [canon(label) for periods in nse_rows.values()
                      for group in periods.values() for label in group]
        patterns = {
            "net_income": ("profitaftertax", "netprofitaftertax", "totalprofitlossforperiod",
                           "profitlossfortheperiod", "profitlossattributabletoowners"),
            "equity": ("totalequity", "equityattributabletoowners", "equitycapital"),
            "assets": ("totalassets",),
            "debt": ("borrowings", "totaldebt"),
            "cash": ("cashandcashequivalents",),
            "pbt": ("profitbeforetax",),
            "finance_cost": ("financecost",),
            "depreciation_amortisation": ("depreciation",),
            "operating_cash_flow": ("netcashflowsfromusedinoperatingactivities",
                                     "netcashflowfromoperatingactivities"),
            "capex": ("purchaseofpropertyplantequipment", "expenditureonpropertyplantequipment",
                      "purchaseofintangibleassets"),
            "share_capital": ("paidupequitysharecapital",),
            "face_value": ("facevalueofequitysharecapital",),
        }
        for concept, needles in patterns.items():
            if any(any(needle in label for needle in needles) for label in all_labels):
                concept_presence.add(concept)
        has_price = db.execute(
            "SELECT 1 FROM daily_prices WHERE symbol=? AND close IS NOT NULL LIMIT 1",
            (symbol.upper(),)).fetchone() is not None
        if has_price:
            concept_presence.add("price")
        if {"share_capital", "face_value"} <= concept_presence:
            concept_presence.add("shares")

        ratio_inputs = {
            "PE": ["net_income", "price", "shares"],
            "PB": ["equity", "price", "shares"],
            "EV/EBITDA": ["pbt", "finance_cost", "depreciation_amortisation",
                          "debt", "cash", "price", "shares"],
            "ROA": ["net_income", "assets"],
            "ROE": ["net_income", "equity"],
            "ROCE": ["pbt", "finance_cost", "equity", "debt"],
            "earnings_growth (loader-derived)": ["net_income"],
        }
        ratios = {}
        for name, needed in ratio_inputs.items():
            missing = [concept for concept in needed if concept not in concept_presence]
            ratios[name] = {
                "nse_statement_concepts_found": [concept for concept in needed
                                                   if concept in concept_presence],
                "not_seen_or_not_nse_statement_input": missing,
                "status": "INPUT_CONCEPTS_SEEN" if not missing else "INPUTS_INCOMPLETE",
            }

        return {
            "symbol": symbol.upper(),
            "scope": "one symbol; compares stored Upstox values with NSE-only inventory calculations; no BSE fallback",
            "upstox_snapshot_date": up["snapshot_date"],
            "upstox_period_end": up["period_end"],
            "nse_filing_periods": sorted(nse_rows, reverse=True),
            "upstox_ratio_values": {
                "P/E": up["pe"], "P/B": up["pb"], "EV/EBITDA": up["ev_ebitda"],
                "ROE": up["roe"], "ROCE": up["roce"], "earnings_growth": up["earnings_growth"],
                "raw_API_key_ratios": direct_ratios,
            },
            "upstox_statement_values": {
                "latest_net_income": up["latest_net_income"],
                "previous_net_income": up["previous_net_income"],
                "latest_operating_cash_flow": up["latest_operating_cash_flow"],
            },
            "nse_only_inventory_values": {
                name: nse_inventory_values.get(name) for name in (
                    "pe", "pb", "ev_ebitda", "roa", "roe", "roce", "earnings_growth",
                    "latest_net_income", "previous_net_income", "debt_equity",
                    "fcf_yield_ttm_pct", "ocf_ev_yield_ttm_pct")
            },
            "nse_ttm_income_facts": nse_derivation.get("ttm_income_statement"),
            "nse_derivation_missing_inputs": nse_missing,
            "ratio_input_concept_check": ratios,
            "external_or_derived_inputs": {
                "market_price_from_daily_prices": has_price,
                "approximate_shares_from_NSE_paid_up_capital_and_face_value": "shares" in concept_presence,
            },
            "statement_line_item_comparison": line_comparison,
            "statement_line_item_match_counts": {
                section: {"upstox_line_items": len(rows),
                          "nse_label_matches": sum(item["status"] == "MATCHED_LABEL" for item in rows),
                          "no_label_match_found": sum(item["status"] != "MATCHED_LABEL" for item in rows)}
                for section, rows in line_comparison.items()
            },
        }
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--symbol", default="20MICRONS", help="One NSE ticker; default: 20MICRONS")
    parser.add_argument("--output", type=Path, help="Optional JSON report destination")
    args = parser.parse_args()
    report = run_probe(args.db, args.symbol)
    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
        print(f"NSE/Upstox one-stock probe wrote {args.output}")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
