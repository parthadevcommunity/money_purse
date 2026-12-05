import sqlite3
import unittest

from market_analytics.momentum.new_code_transcipt_load_only import get_stock_classification
from market_analytics.publishing.publish_rank_history import _sector_momentum_for_snapshot


class SectorIndexMomentumTests(unittest.TestCase):
    def test_existing_classifications_use_current_index_symbols(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("""
            CREATE TABLE stock_classifications (
                symbol TEXT PRIMARY KEY,
                sector TEXT,
                sector_index TEXT,
                classification_source TEXT,
                updated_at TEXT
            )
        """)
        connection.executemany(
            "INSERT INTO stock_classifications VALUES(?,?,?,?,?)",
            [
                ("FINCO", "Financial Services", "^CNXFINANCE", "Cached", "2026-01-01"),
                ("INDCO", "Industrials", "^CNXCG", "Cached", "2026-01-01"),
                ("TECHCO", "Technology", "^CUSTOMIT", "Cached", "2026-01-01"),
            ],
        )

        self.assertEqual(
            get_stock_classification(connection, "FINCO", "FINCO.NS"),
            ("Financial Services", "NIFTY_FIN_SERVICE.NS"),
        )
        self.assertEqual(
            get_stock_classification(connection, "INDCO", "INDCO.NS"),
            ("Industrials", "^CNXINFRA"),
        )
        self.assertEqual(
            get_stock_classification(connection, "TECHCO", "TECHCO.NS"),
            ("Technology", "^CUSTOMIT"),
        )

    def test_publisher_reports_changes_for_financials_and_industrials(self):
        rows = [
            {"Sector": "Financial Services", "Sector_Index": ""},
            {"Sector": "Industrials", "Sector_Index": ""},
        ]
        prices = {
            "NIFTY_FIN_SERVICE.NS": [
                ("2026-12-03", 100.0),
                ("2026-12-04", 102.0),
            ],
            "^CNXINFRA": [
                ("2026-12-03", 200.0),
                ("2026-12-04", 196.0),
            ],
        }

        summary = _sector_momentum_for_snapshot(rows, prices, "2026-12-04")

        self.assertEqual(summary["Financial Services"]["change_pct"], 2.0)
        self.assertEqual(summary["Financial Services"]["index"], "NIFTY_FIN_SERVICE.NS")
        self.assertEqual(summary["Industrials"]["change_pct"], -2.0)
        self.assertEqual(summary["Industrials"]["index"], "^CNXINFRA")


if __name__ == "__main__":
    unittest.main()
