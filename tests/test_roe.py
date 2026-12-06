import json
import sqlite3
import unittest

from market_analytics.financial_metrics import (
    average_equity,
    calculate_debt_equity,
    calculate_growth_rate,
    calculate_roe,
    calculate_roce,
)
from market_analytics.value.input_inventory import _nse_balance_facts_for_period


class ReturnOnEquityTests(unittest.TestCase):
    def test_roe_uses_average_equity(self):
        self.assertEqual(average_equity(100, 120), 110)
        self.assertAlmostEqual(calculate_roe(22, average_equity(100, 120)), 20)

    def test_roe_rejects_missing_nonfinite_and_zero_equity_inputs(self):
        self.assertIsNone(average_equity(None, 100))
        self.assertIsNone(average_equity(float("nan"), 100))
        self.assertIsNone(calculate_roe(10, 0))
        self.assertIsNone(calculate_roe(float("inf"), 100))

    def test_shared_return_leverage_and_growth_calculations(self):
        self.assertAlmostEqual(calculate_roce(20, 100), 20)
        self.assertAlmostEqual(calculate_debt_equity(20, 100), 0.2)
        self.assertAlmostEqual(calculate_growth_rate(150, 100), 50)
        self.assertAlmostEqual(calculate_growth_rate(10, -10), 200)
        self.assertIsNone(calculate_roce(20, 0))
        self.assertIsNone(calculate_debt_equity(20, 0))
        self.assertIsNone(calculate_growth_rate(10, 0))

    def test_value_roe_inputs_use_equity_from_matching_opening_and_closing_periods(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE value_rendered_filing_imports(
            symbol TEXT, period_end TEXT, consolidation TEXT, status TEXT, filing_date TEXT,
            source_currency TEXT, source_scale TEXT, candidates_json TEXT, rows_json TEXT
        )""")
        for period_end, equity in (("2025-09-30", 100), ("2026-09-30", 120)):
            db.execute(
                "INSERT INTO value_rendered_filing_imports VALUES(?,?,?,?,?,?,?,?,?)",
                ("TEST", period_end, "Consolidated", "PARSED", period_end,
                 "INR", "CRORE", "{}", json.dumps([{
                     "label": "Total equity attributable to owners of parent",
                     "section": "Balance Sheet",
                     "raw_values": [str(equity)],
                     "numeric_values": [str(equity)],
                     "column_contexts": ["current_balance"],
                 }])),
            )
        current_filing = db.execute(
            "SELECT * FROM value_rendered_filing_imports WHERE period_end='2026-09-30'"
        ).fetchone()

        opening = _nse_balance_facts_for_period(db, "TEST", current_filing, "2025-09-30")
        closing = _nse_balance_facts_for_period(db, "TEST", current_filing, "2026-09-30")

        self.assertAlmostEqual(
            calculate_roe(22, average_equity(opening["owner_equity"], closing["owner_equity"])),
            20,
        )
        db.close()


if __name__ == "__main__":
    unittest.main()
