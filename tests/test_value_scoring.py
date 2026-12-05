from __future__ import annotations

import sqlite3
import unittest

import market_analytics.value.value_fundamentals as filing_value
from market_analytics.value.value_stock_scoring import normalize, score_rows


class ValueScoringTests(unittest.TestCase):
    def setUp(self):
        self.value_rows = [
            {"SYMBOL": "AAA", "SECTOR": "Technology", "PE": 5, "PB": 1,
             "EV_EBITDA": 5, "FCF_YIELD": 10, "OCF_EV_YIELD": 10, "ROE": 20,
             "ROCE": 25, "DEBT_EQUITY": 0.1, "EARNINGS_GROWTH": 30,
             "REPORT_PERIOD": "2026-09-30", "AS_OF_DATE": "2026-11-01", "SOURCE": "fixture"},
            {"SYMBOL": "BBB", "SECTOR": "Technology", "PE": 10, "PB": 2,
             "EV_EBITDA": 10, "FCF_YIELD": 5, "OCF_EV_YIELD": 5, "ROE": 15,
             "ROCE": 20, "DEBT_EQUITY": 0.5, "EARNINGS_GROWTH": 15,
             "REPORT_PERIOD": "2026-09-30", "AS_OF_DATE": "2026-11-01", "SOURCE": "fixture"},
            {"SYMBOL": "CCC", "SECTOR": "Technology", "PE": 15, "PB": 3,
             "EV_EBITDA": 15, "FCF_YIELD": 0, "OCF_EV_YIELD": 0, "ROE": 10,
             "ROCE": 15, "DEBT_EQUITY": 1.0, "EARNINGS_GROWTH": 0,
             "REPORT_PERIOD": "2026-09-30", "AS_OF_DATE": "2026-11-01", "SOURCE": "fixture"},
        ]

    def test_csv_value_scorer_ranks_best_middle_and_worst_peer(self):
        rows = score_rows([normalize(row) for row in self.value_rows])
        self.assertEqual([(row["SYMBOL"], row["VALUE_RANK"]) for row in rows],
                         [("AAA", 1), ("BBB", 2), ("CCC", 3)])
        self.assertEqual([row["VALUE_SCORE"] for row in rows], [100.0, 50.0, 0.0])
        self.assertTrue(all(row["DATA_COVERAGE"] == 100 for row in rows))

    def test_filing_value_scorer_creates_rank_snapshot_from_synthetic_records(self):
        records = []
        for row in self.value_rows:
            records.append({
                "symbol": row["SYMBOL"], "sector": row["SECTOR"],
                "filing_date": "2026-11-01",
                "metrics": {key: row[key] for key in filing_value.WEIGHTS},
                "validation_status": "ACCEPTED", "provenance_status": "VERIFIED_XBRL",
                "unit_validation_status": "VALIDATED", "source_filing_id": "fixture-" + row["SYMBOL"],
                "source_checksum": "fixture-checksum", "statement_basis": "consolidated",
            })
        with sqlite3.connect(":memory:") as db:
            filing_value.ensure_schema(db)
            scored = filing_value.score_snapshot(db, records, "2026-11-29")
            self.assertEqual([(row["symbol"], row["value_rank"]) for row in scored],
                             [("AAA", 1), ("BBB", 2), ("CCC", 3)])
            self.assertEqual([row["value_score"] for row in scored], [100.0, 50.0, 0.0])
            saved = db.execute(
                "SELECT COUNT(*),COUNT(value_rank) FROM value_factor_scores WHERE snapshot_date='2026-11-29'"
            ).fetchone()
            self.assertEqual(saved, (3, 3))

    def test_incomplete_record_does_not_receive_rank(self):
        rows = [normalize(row) for row in self.value_rows]
        rows[0]["PE"] = None
        rows[0]["PB"] = None
        scored = score_rows(rows)
        incomplete = next(row for row in scored if row["SYMBOL"] == "AAA")
        self.assertEqual(incomplete["DATA_COVERAGE"], 75)
        self.assertEqual(incomplete["SCORE_STATUS"], "Incomplete")
        self.assertIsNone(incomplete["VALUE_RANK"])


if __name__ == "__main__":
    unittest.main()
