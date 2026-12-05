import json
import sqlite3
import unittest

from market_analytics.growth.growth_nse_gap_scan import symbols_needing_nse_refresh
from market_analytics.growth.growth_ranking import (
    _filing_statement_value,
    _growth_value,
    cagr,
    enrich_from_rendered_filings,
    ensure_schema,
    extract_observations,
    growth_rate,
    percentile,
    score,
)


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
        db.execute("INSERT INTO upstox_fundamentals_history VALUES(?,?,?,?,?)", ("ABC", "A Co", "Tech", "2026-01-01", json.dumps(payload)))
        self.assertEqual(extract_observations(db), 1)
        row = db.execute("SELECT period_end,revenue,ebitda,pat,eps,operating_cash_flow FROM growth_financials").fetchone()
        self.assertEqual(row, ("2025-03-31", 12, None, 2, 1, None))

    def test_uses_populated_standalone_when_available_consolidated_is_empty(self):
        db = sqlite3.connect(":memory:")
        ensure_schema(db)
        db.execute("CREATE TABLE upstox_fundamentals_history(symbol,company,sector,snapshot_date,raw_payload_json)")
        db.execute("CREATE TABLE stock_classifications(symbol,sector)")
        payload = {
            "endpoint_status": {
                "income_statement": "available",
                "income_statement_standalone": "available",
            },
            "endpoints": {
                "income_statement": {
                    "type": "consolidated", "units_in": "crore", "full_statement": [],
                },
                "income_statement_standalone": {
                    "type": "standalone", "units_in": "crore", "full_statement": [
                        {"particular": "Total Revenue", "history": [
                            {"period": "Mar 2025", "value": 100},
                            {"period": "Mar 2026", "value": 120},
                        ]},
                        {"particular": "Profit After Tax", "history": [
                            {"period": "Mar 2025", "value": 5},
                            {"period": "Mar 2026", "value": 6},
                        ]},
                    ],
                },
            },
            "key_ratios": [],
        }
        db.execute(
            "INSERT INTO upstox_fundamentals_history VALUES(?,?,?,?,?)",
            ("DCBBANK", "DCB Bank Limited", "Financial Services", "2026-12-02", json.dumps(payload)),
        )

        self.assertEqual(extract_observations(db), 2)
        rows = db.execute(
            "SELECT statement_basis,financial_year,revenue,pat FROM growth_financials ORDER BY financial_year"
        ).fetchall()
        self.assertEqual(rows, [
            ("standalone", "2025", 100, 5),
            ("standalone", "2026", 120, 6),
        ])

    def test_enriches_filing_only_company_and_calculates_ebitda_from_ebit_once(self):
        db = sqlite3.connect(":memory:")
        ensure_schema(db)
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE value_stock_universe(symbol TEXT PRIMARY KEY, company TEXT, sector TEXT, active INTEGER);
        CREATE TABLE stock_classifications(symbol TEXT PRIMARY KEY, sector TEXT);
        CREATE TABLE value_rendered_filing_imports(
            symbol TEXT, company_name TEXT, period_end TEXT, filing_date TEXT, consolidation TEXT,
            source_scale TEXT, rows_json TEXT, candidates_json TEXT, source_url TEXT,
            validation_status TEXT, extraction_confidence TEXT, status TEXT
        );
        """)
        db.execute("INSERT INTO value_stock_universe VALUES('NEWCO','New Company','Industrials',1)")
        labels = [
            ("Total Revenue From Operations", "40", "100", "80"),
            ("Total expenses", "25", "70", "60"),
            ("Finance costs", "2", "5", "4"),
            ("Depreciation, depletion and amortisation expense", "1", "3", "2"),
            ("Total profit (loss) for period", "5", "20", "15"),
            ("Basic earnings (loss) per share from continuing operations", "0.5", "2", "1.5"),
            ("Diluted earnings (loss) per share from continuing and discontinued operations",
             "0.6", "2.5", "2"),
        ]
        candidates = {
            "fact_validation": {
                key: {"status": "AVAILABLE"}
                for key in ("operating_cash_flow", "total_debt", "total_equity", "cash")
            },
            "normalized_inputs_crore": {
                "operating_cash_flow": "10",
                "total_debt": "20",
                "total_equity": "100",
                "cash": "5",
            },
        }
        for year, multiplier in ((2025, 1), (2026, 1.2)):
            annual_context = "current_ytd" if year == 2025 else "fy"
            rows = [
                {"label": label, "section": "Financial Results — NBFC",
                 "numeric_values": [str(float(value) * multiplier) for value in (quarter, ytd, prior_ytd)],
                 "column_contexts": ["current_quarter", annual_context, "previous_ytd"]}
                for label, quarter, ytd, prior_ytd in labels
            ]
            db.execute(
                "INSERT INTO value_rendered_filing_imports VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("NEWCO", "New Company", f"{year}-03-31", f"{year}-05-01",
                 "Consolidated", "CRORE", json.dumps(rows), json.dumps(candidates),
                 f"https://example.test/{year}", "REVIEW_REQUIRED", "MEDIUM", "PARSED"),
            )

        enrich_from_rendered_filings(db)
        rows = db.execute(
            "SELECT financial_year,revenue,pat,eps,ebitda,operating_margin FROM growth_financials "
            "WHERE symbol='NEWCO' ORDER BY financial_year"
        ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            (rows[0]["revenue"], rows[0]["pat"], rows[0]["eps"]),
            (100, 20, 2.5),
        )
        self.assertAlmostEqual(rows[0]["ebitda"], 38)
        self.assertAlmostEqual(rows[0]["operating_margin"], 35)
        self.assertEqual(
            (rows[1]["revenue"], rows[1]["pat"], rows[1]["eps"]),
            (120, 24, 3),
        )
        self.assertAlmostEqual(rows[1]["ebitda"], 45.6)
        self.assertAlmostEqual(rows[1]["operating_margin"], 35)
        result = score(db, snapshot_date="2026-12-03", min_coverage=0, min_peer_count=1)
        self.assertEqual(
            result["records"][0][0]["audit"]["source_validation_status"],
            "REVIEW_REQUIRED",
        )

    def test_filing_value_rejects_nonannual_context(self):
        self.assertIsNone(_filing_statement_value({
            "numeric_values": ["10", "20"],
            "column_contexts": ["current_quarter", "previous_ytd"],
        }))

    def test_cagr_uses_fiscal_year_span_when_a_year_is_missing(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        ensure_schema(db)
        db.executemany(
            """INSERT INTO growth_financials(
                symbol,financial_year,period_end,statement_basis,revenue,source,
                source_snapshot_date,raw_observation_json
            ) VALUES('GAP',?,?,'consolidated',?,'test','2026-01-01','{}')""",
            [("2023", "2023-03-31", 100), ("2025", "2025-03-31", 400)],
        )
        rows = db.execute(
            "SELECT * FROM growth_financials WHERE symbol='GAP' ORDER BY period_end"
        ).fetchall()
        self.assertAlmostEqual(_growth_value(rows, "revenue"), 100)

    def test_gap_refresh_includes_unranked_active_symbols(self):
        db = sqlite3.connect(":memory:")
        ensure_schema(db)
        db.executescript("""
        CREATE TABLE value_stock_universe(symbol TEXT PRIMARY KEY, active INTEGER);
        INSERT INTO value_stock_universe VALUES('GAP',1),('FULL',1),('NEW',1);
        INSERT INTO growth_scores(snapshot_date,symbol,data_coverage,eligible,audit_json)
            VALUES('2026-12-03','GAP',0.8,1,'{}'),('2026-12-03','FULL',1,1,'{}');
        """)
        self.assertEqual(
            symbols_needing_nse_refresh(db, "2026-12-03"),
            {"GAP", "NEW"},
        )
        self.assertEqual(
            symbols_needing_nse_refresh(db, "2026-12-03", "new"),
            {"NEW"},
        )


if __name__ == "__main__":
    unittest.main()
