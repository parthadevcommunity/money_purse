from __future__ import annotations

import sqlite3
import json
import unittest
from decimal import Decimal

from market_analytics.value.rendered_filing_ingest import (
    _candidate_metrics,
    _normalize_to_crore,
    _resolve_fact,
    ensure_schema,
    parse_rendered_filing,
    select_latest_filings,
)
from market_analytics.value.input_inventory import _ttm_cash_flows


class RenderedFilingIngestTests(unittest.TestCase):
    def test_parses_different_nse_row_shapes_and_indian_grouping(self):
        html = """<html><body>
          <h2>Statement of Asset and Liabilities</h2><p>Amount in (Lakhs)</p>
          <table>
            <tr><td></td><td>Nature of report standalone or consolidated</td><td>Consolidated</td></tr>
            <tr><td>1</td><td>Total equity</td><td>11,32,64,800.00</td></tr>
            <tr><td>(a)</td><td>Borrowings, current</td><td>95,20,800.00</td></tr>
            <tr><td></td><td>Cash and cash equivalents</td><td>1,81,72,300.00</td></tr>
          </table>
          <h2>Cash flow statement, indirect</h2>
          <table><tr><td></td><td>Net cash flows from (used in) operating activities</td><td>93,05,500.00</td></tr>
                 <tr><td></td><td>Purchase of property, plant and equipment</td><td>52,81,300.00</td></tr></table>
        </body></html>"""
        rows, parsed = parse_rendered_filing(html)
        self.assertEqual(parsed["metadata"]["scale"], "LAKHS")
        self.assertEqual(parsed["candidate_rows"]["total_equity"][0]["numeric_values"], ["113264800.00"])
        self.assertEqual(parsed["candidate_rows"]["operating_cash_flow"][0]["numeric_values"], ["9305500.00"])
        self.assertEqual(len(rows), 6)

    def test_candidate_metrics_keep_values_in_review_and_derive_safe_ratios(self):
        parsed = {
            "metadata": {"currency": "INR", "scale": "LAKHS"},
            "candidate_rows": {
                "operating_cash_flow": [{"numeric_values": ["2452.08"]}],
                "capex_ppe": [{"numeric_values": ["3133.04"]}],
                "debt_current": [{"numeric_values": ["13284.67"]}],
                "debt_noncurrent": [{"numeric_values": ["1206.00"]}],
                "total_equity": [{"numeric_values": ["51454.99"]}],
                "cash": [{"numeric_values": ["2626.41"]}],
                "paid_up_share_capital": [{"numeric_values": ["1764.33", "1764.33"],
                                           "column_contexts": ["current_ytd", "current_ytd"]}],
                "face_value": [{"numeric_values": ["5", "5"],
                                "column_contexts": ["current_ytd", "current_ytd"]}],
            },
        }
        result = _candidate_metrics(parsed, ("2026-11-27", 178.83))
        self.assertEqual(result["status"], "REVIEW")
        self.assertEqual(Decimal(result["fcf"]), Decimal("-680.96"))
        self.assertEqual(Decimal(result["debt_equity"]).quantize(Decimal("0.001")), Decimal("0.282"))
        self.assertEqual(Decimal(result["market_cap_crore_approx"]).quantize(Decimal("0.01")), Decimal("631.03"))
        self.assertIsNone(result["ttm"])
        self.assertEqual(result["validation_status"], "REVIEW_REQUIRED")

    def test_latest_filing_prefers_latest_consolidated_and_falls_back_to_standalone(self):
        records = [
            {"symbol": "AAA", "consolidated": "Standalone", "qe_Date": "30-SEP-2026",
             "broadcast_Date": "01-Oct-2026", "ixbrl": "https://example.com/a"},
            {"symbol": "AAA", "consolidated": "Consolidated", "qe_Date": "30-JUN-2026",
             "broadcast_Date": "01-Aug-2026", "ixbrl": "https://example.com/b"},
            {"symbol": "BBB", "consolidated": "Standalone", "qe_Date": "30-SEP-2026",
             "broadcast_Date": "01-Oct-2026", "ixbrl": "https://example.com/c"},
        ]
        selected = select_latest_filings(records, {"AAA", "BBB", "CCC"})
        self.assertEqual(selected["AAA|consolidated"]["ixbrl"], "https://example.com/b")
        self.assertEqual(selected["AAA|standalone"]["ixbrl"], "https://example.com/a")
        self.assertEqual(selected["BBB|standalone"]["ixbrl"], "https://example.com/c")
        self.assertNotIn("CCC|consolidated", selected)

    def test_schema_staging_does_not_create_accepted_financial_records(self):
        with sqlite3.connect(":memory:") as db:
            ensure_schema(db)
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("value_rendered_filing_imports", tables)
            self.assertIn("value_stock_universe", tables)
            self.assertNotIn("value_financials", tables)

    def test_period_headers_select_h1_ytd_not_quarter(self):
        html = """<h2>Cash flow statement, indirect</h2><table>
          <tr><td></td><td>Date of start of reporting period</td><td>01-07-2026</td><td>01-04-2026</td></tr>
          <tr><td></td><td>Date of end of reporting period</td><td>30-09-2026</td><td>30-09-2026</td></tr>
          <tr><td></td><td>Net cash flows from (used in) operating activities</td><td>900</td><td>2452.08</td></tr>
          <tr><td></td><td>Purchase of property, plant and equipment</td><td>(1100)</td><td>(3133.04)</td></tr>
        </table><p>Amount in (Lakhs)</p><p>Presentation currency INR</p>"""
        _, parsed = parse_rendered_filing(html, "2026-09-30")
        result = _candidate_metrics(parsed, None)
        self.assertEqual(result["raw_inputs"]["operating_cash_flow"], "2452.08")
        self.assertEqual(result["raw_inputs"]["capex"], "3133.04")
        self.assertEqual(result["normalized_inputs_crore"]["free_cash_flow"], "-6.8096")
        self.assertEqual(parsed["candidate_rows"]["operating_cash_flow"][0]["column_contexts"],
                         ["current_quarter", "current_ytd"])

    def test_conflicting_ytd_facts_are_rejected(self):
        value, status = _resolve_fact({"operating_cash_flow": [
            {"section": "Cash flow statement", "label": "OCF",
             "numeric_values": ["100", "200"],
             "column_contexts": ["current_ytd", "current_ytd"]}]},
            "operating_cash_flow", flow=True, period="current_ytd")
        self.assertIsNone(value)
        self.assertEqual(status["status"], "AMBIGUOUS")

    def test_supported_and_unknown_units(self):
        expected = {"INR": "0.0000001", "THOUSAND INR": "0.0001",
                    "LAKHS": "0.01", "CRORES": "1"}
        for unit, factor in expected.items():
            value, actual = _normalize_to_crore(Decimal("1"), "INR", unit)
            self.assertEqual(actual, Decimal(factor))
            self.assertIsNotNone(value)
        self.assertEqual(_normalize_to_crore(Decimal("1"), "INR", "UNKNOWN"), (None, None))
        self.assertEqual(_normalize_to_crore(Decimal("1"), "USD", "CRORE"), (None, None))

    def test_negative_capex_is_normalized_and_leases_stay_separate(self):
        parsed = {"metadata": {"currency": "INR", "scale": "CRORES", "filing_period_end": "2026-09-30"},
                  "candidate_rows": {
                      "operating_cash_flow": [{"section": "cash flow", "numeric_values": ["100"], "column_contexts": ["current_ytd"]}],
                      "capex_ppe": [{"section": "cash flow", "numeric_values": ["-40"], "column_contexts": ["current_ytd"]}],
                      "debt_current": [{"section": "balance sheet", "numeric_values": ["10"], "column_contexts": ["current_balance"]}],
                      "debt_noncurrent": [{"section": "balance sheet", "numeric_values": ["20"], "column_contexts": ["current_balance"]}],
                      "total_equity": [{"section": "balance sheet", "numeric_values": ["50"], "column_contexts": ["current_balance"]}],
                      "cash": [{"section": "balance sheet", "numeric_values": ["5"], "column_contexts": ["current_balance"]}],
                      "lease_liabilities_current": [{"section": "balance sheet", "numeric_values": ["2"], "column_contexts": ["current_balance"]}],
                      "lease_liabilities_noncurrent": [{"section": "balance sheet", "numeric_values": ["3"], "column_contexts": ["current_balance"]}],
                  }}
        result = _candidate_metrics(parsed, None)
        self.assertEqual(result["normalized_inputs_crore"]["capex"], "40")
        self.assertEqual(result["normalized_inputs_crore"]["free_cash_flow"], "60")
        self.assertEqual(result["normalized_inputs_crore"]["total_debt"], "30")
        self.assertEqual(result["normalized_inputs_crore"]["lease_liabilities"], "5")
        self.assertIsNone(result["enterprise_value_excluding_leases_crore_approx"])
        self.assertIsNone(result["enterprise_value_including_leases_crore_approx"])

    def test_ttm_requires_all_three_matching_period_filings_and_tracks_lineage(self):
        with sqlite3.connect(":memory:") as db:
            ensure_schema(db)
            periods = [
                ("2026-03-31", "2025-04-01", "Audited", 103.5949, 26.3589, 1.2266),
                ("2025-09-30", "2025-04-01", "Unaudited", 52.4391, 15.7328, 0.0),
                ("2026-09-30", "2026-04-01", "Unaudited", 24.5208, 31.3304, 0.5032),
            ]
            for i, (end, start, audit, ocf, capex, proceeds) in enumerate(periods):
                candidates = {"status": "REVIEW", "validation_status": "AVAILABLE_NOT_INDEPENDENTLY_VERIFIED",
                              "filing_metadata": {"flow_period_start": start, "audit_status_ytd": audit,
                                                  "currency": "INR"},
                              "capex_definition": ["capex_ppe"],
                              "raw_inputs": {"operating_cash_flow": str(ocf), "capex_ppe": str(capex),
                                             "ppe_disposal_proceeds": str(proceeds)},
                              "normalized_inputs_crore": {"operating_cash_flow": str(ocf), "capex": str(capex),
                                                          "ppe_disposal_proceeds": str(proceeds)},
                              "cash_flow_definition": "net_ocf_minus_ppe_and_intangibles"}
                db.execute("""INSERT INTO value_rendered_filing_imports(
                    filing_key,symbol,filing_type,period_end,filing_date,consolidation,source_url,
                    source_scale,candidates_json,status,parser_version,fetched_at)
                    VALUES(?,?,?,?,?,'Consolidated','https://example.test','CRORE',?,'PARSED','test','now')""",
                    (f"key{i}", "TEST", "Integrated Filing", end, end,
                     json.dumps(candidates)))
            db.row_factory = sqlite3.Row
            current = db.execute("select * from value_rendered_filing_imports where period_end='2026-09-30'").fetchone()
            result, missing = _ttm_cash_flows(db, "TEST", current)
            self.assertEqual(missing, [])
            self.assertAlmostEqual(result["amounts_crore"]["operating_cash_flow"], 75.6766)
            self.assertAlmostEqual(result["amounts_crore"]["capex"], 41.9565)
            self.assertAlmostEqual(result["amounts_crore"]["fcf_before_asset_sales"], 33.7201)
            self.assertEqual(len(result["lineage"]), 3)


if __name__ == "__main__":
    unittest.main()
