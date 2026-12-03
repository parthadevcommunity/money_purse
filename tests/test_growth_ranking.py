import sqlite3
import unittest

from growth_ranking import cagr, ensure_schema, extract_observations, growth_rate, percentile, score


class GrowthRankingTests(unittest.TestCase):
    def test_growth_and_invalid_negative_cagr(self):
        self.assertAlmostEqual(growth_rate(150, 100), 50)
        self.assertAlmostEqual(growth_rate(10, -10), 200)
        self.assertIsNone(cagr(-10, 15, 2))
        self.assertAlmostEqual(cagr(100, 144, 2), 20)

    def test_percentiles_and_weighted_score(self):
        self.assertEqual(percentile(2, [1, 2, 3]), 50)
        db = sqlite3.connect(":memory:")
        ensure_schema(db)
        for symbol, rev, roe in [("A", 10, 5), ("B", 20, 10), ("C", 30, 15)]:
            for year, amount in [("2023", 100), ("2024", 100 + rev), ("2025", 100 + rev * 2)]:
                db.execute("""INSERT INTO growth_financials(symbol,financial_year,period_end,statement_basis,
                 revenue,roe,source,source_snapshot_date,raw_observation_json,sector) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                 (symbol, year, f"{year}-03-31", "consolidated", amount, roe, "synthetic", "2026-01-01", "{}", "Tech"))
        result = score(db, min_coverage=0, min_peer_count=2)
        self.assertEqual(result["companies"], 3)
        self.assertTrue(all(x[2] >= 0 for x in result["records"]))

    def test_extracts_actual_shapes_with_missing_fields_left_null(self):
        db = sqlite3.connect(":memory:")
        ensure_schema(db)
        db.execute("CREATE TABLE upstox_fundamentals_history(symbol,company,sector,snapshot_date,raw_payload_json)")
        db.execute("CREATE TABLE stock_classifications(symbol,sector)")
        payload = {"endpoint_status": {"income_statement": "available"}, "endpoints": {
            "income_statement": {"type": "consolidated", "units_in": "crore", "full_statement": [
                {"particular": "Revenue", "history": [{"period": "Mar 2025", "value": 12}]},
                {"particular": "Profit After Tax", "history": [{"period": "Mar 2025", "value": 2}]},
                {"particular": "EPS - Diluted", "history": [{"period": "Mar 2025", "value": 1}]},]},
            "key_ratios": []}}
        import json
        db.execute("INSERT INTO upstox_fundamentals_history VALUES(?,?,?,?,?)", ("ABC", "A Co", "Tech", "2026-01-01", json.dumps(payload)))
        self.assertEqual(extract_observations(db), 1)
        row = db.execute("SELECT revenue,ebitda,pat,eps,operating_cash_flow FROM growth_financials").fetchone()
        self.assertEqual(row, (12, None, 2, 1, None))


if __name__ == "__main__":
    unittest.main()
