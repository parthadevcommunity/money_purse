from __future__ import annotations

import sqlite3
import unittest
from decimal import Decimal

from value.rendered_filing_ingest import (
    _candidate_metrics,
    ensure_schema,
    parse_rendered_filing,
    select_latest_filings,
)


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
            "metadata": {"scale": "LAKHS"},
            "candidate_rows": {
                "operating_cash_flow": [{"numeric_values": ["2452.08"]}],
                "capex_ppe": [{"numeric_values": ["3133.04"]}],
                "debt_current": [{"numeric_values": ["13284.67"]}],
                "debt_noncurrent": [{"numeric_values": ["1206.00"]}],
                "total_equity": [{"numeric_values": ["51454.99"]}],
                "cash": [{"numeric_values": ["2626.41"]}],
                "paid_up_share_capital": [{"numeric_values": ["1764.33", "1764.33"]}],
                "face_value": [{"numeric_values": ["5", "5"]}],
            },
        }
        result = _candidate_metrics(parsed, ("2026-11-27", 178.83))
        self.assertEqual(result["status"], "REVIEW")
        self.assertEqual(Decimal(result["fcf"]), Decimal("-680.96"))
        self.assertEqual(Decimal(result["debt_equity"]).quantize(Decimal("0.001")), Decimal("0.282"))
        self.assertEqual(Decimal(result["market_cap_crore_approx"]).quantize(Decimal("0.01")), Decimal("631.03"))
        self.assertIsNotNone(result["six_month_fcf_yield_pct"])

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
        self.assertEqual(selected["AAA"]["ixbrl"], "https://example.com/b")
        self.assertEqual(selected["BBB"]["ixbrl"], "https://example.com/c")
        self.assertNotIn("CCC", selected)

    def test_schema_staging_does_not_create_accepted_financial_records(self):
        with sqlite3.connect(":memory:") as db:
            ensure_schema(db)
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("value_rendered_filing_imports", tables)
            self.assertIn("value_stock_universe", tables)
            self.assertNotIn("value_financials", tables)


if __name__ == "__main__":
    unittest.main()
