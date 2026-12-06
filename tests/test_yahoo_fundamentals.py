import json
import sqlite3
import unittest
from unittest.mock import patch

from market_analytics.value.input_inventory import rebuild_inventory
from market_analytics.yahoo_fundamentals import (
    ensure_schema as ensure_yahoo_schema,
    fetch_symbol,
    growth_rows,
    load_latest_payload,
    refresh_database,
    value_candidates,
    yahoo_ticker_for,
)


def statement(periods, rows):
    return {"periods": periods, "rows": rows}


class YahooFundamentalsTests(unittest.TestCase):
    def test_ticker_mapping_and_value_metric_normalization(self):
        self.assertEqual(yahoo_ticker_for("M&M"), "M&M.NS")
        self.assertEqual(yahoo_ticker_for("RELIANCE"), "RELIANCE.NS")

        payload = {
            "info": {
                "financialCurrency": "INR",
                "sharesOutstanding": 100_000_000,
                "currentPrice": 100,
            },
            "statements": {
                "ttm_income": statement(
                    ["2025-09-30"],
                    {"Net Income": [1_000_000_000], "EBITDA": [2_000_000_000], "EBIT": [1_500_000_000]},
                ),
                "ttm_cashflow": statement(
                    ["2025-09-30"],
                    {"Operating Cash Flow": [1_000_000_000], "Capital Expenditure": [-200_000_000]},
                ),
                "quarterly_balance": statement(
                    ["2025-09-30", "2024-09-30"],
                    {
                        "Stockholders Equity": [5_000_000_000, 4_000_000_000],
                        "Total Debt": [1_000_000_000, 1_000_000_000],
                        "Cash And Cash Equivalents": [500_000_000, 500_000_000],
                        "Invested Capital": [6_000_000_000, 5_000_000_000],
                        "Total Assets": [8_000_000_000, 7_000_000_000],
                    },
                ),
            },
        }

        result = value_candidates(payload, market_price=None)
        metrics = result["metrics"]
        self.assertAlmostEqual(result["market_cap"], 1_000)
        self.assertAlmostEqual(result["free_cash_flow"], 80)
        self.assertAlmostEqual(metrics["pe"], 10)
        self.assertAlmostEqual(metrics["pb"], 2)
        self.assertAlmostEqual(metrics["roe"], 100 / 450 * 100)
        self.assertAlmostEqual(metrics["roce"], 150 / 550 * 100)
        self.assertAlmostEqual(metrics["fcf_yield"], 8)

    def test_growth_rows_require_inr_and_matching_fiscal_year_balance(self):
        payload = {
            "info": {"currency": "INR"},
            "statements": {
                "annual_income": statement(
                    ["2024-03-31", "2025-03-31"],
                    {
                        "Total Revenue": [10_000_000_000, 12_000_000_000],
                        "EBITDA": [2_000_000_000, 2_500_000_000],
                        "Net Income": [1_000_000_000, 1_200_000_000],
                        "EBIT": [1_500_000_000, 1_800_000_000],
                        "Basic EPS": [10, 12],
                    },
                ),
                "annual_cashflow": statement(
                    ["2024-03-31", "2025-03-31"],
                    {"Operating Cash Flow": [1_500_000_000, 1_800_000_000]},
                ),
                "annual_balance": statement(
                    ["2023-03-31", "2024-03-31", "2025-03-31"],
                    {
                        "Stockholders Equity": [4_000_000_000, 5_000_000_000, 6_000_000_000],
                        "Total Debt": [1_000_000_000, 1_000_000_000, 1_000_000_000],
                        "Invested Capital": [5_000_000_000, 6_000_000_000, 7_000_000_000],
                    },
                ),
            },
        }
        rows = growth_rows(payload, "ABC")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["statement_basis"], "yahoo-unspecified")
        self.assertEqual(rows[1]["revenue"], 1_200)
        self.assertEqual(rows[1]["eps"], 12)
        self.assertAlmostEqual(rows[1]["roe"], 120 / 550 * 100)

        payload["info"]["currency"] = "USD"
        usd_rows = growth_rows(payload, "ABC")
        self.assertIsNone(usd_rows[1]["revenue"])
        self.assertIsNone(usd_rows[1]["roe"])

    def test_cache_prevents_duplicate_fetch_and_rate_limit_run_resumes(self):
        db = sqlite3.connect(":memory:")
        fake_payload = {"info": {"currency": "INR"}, "statements": {}}
        with patch(
            "market_analytics.yahoo_fundamentals.fetch_symbol",
            return_value=("ABC.NS", "available", fake_payload, {}),
        ) as fetch:
            first = refresh_database(db, symbols={"ABC"}, delay_seconds=0)
            second = refresh_database(db, symbols={"ABC"}, delay_seconds=0)
        self.assertEqual(first["fetched"], 1)
        self.assertEqual(second["cached"], 1)
        self.assertEqual(fetch.call_count, 1)
        cached = load_latest_payload(db, "ABC")
        self.assertEqual(cached["info"]["currency"], "INR")

        with patch(
            "market_analytics.yahoo_fundamentals.fetch_symbol",
            side_effect=[
                ("A.NS", "rate_limited", {}, {"info": "HTTP 429"}),
                ("B.NS", "available", fake_payload, {}),
            ],
        ) as fetch:
            stopped = refresh_database(db, symbols={"A", "B"}, delay_seconds=0)
            resumed = refresh_database(db, symbols={"A", "B"}, delay_seconds=0)
        self.assertTrue(stopped["stopped_early"])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(resumed["fetched"], 1)
        self.assertEqual(resumed["cached"], 1)

    def test_empty_yahoo_response_is_not_reported_as_available(self):
        class EmptyTicker:
            def get_info(self):
                return {}

            @property
            def income_stmt(self):
                return None

            @property
            def balance_sheet(self):
                return None

            @property
            def cashflow(self):
                return None

            @property
            def quarterly_balance_sheet(self):
                return None

            @property
            def ttm_income_stmt(self):
                return None

            @property
            def ttm_cashflow(self):
                return None

        with patch("market_analytics.yahoo_fundamentals.yf.Ticker", return_value=EmptyTicker()):
            _, status, _, _ = fetch_symbol("ABC", delay_seconds=0)
        self.assertEqual(status, "failed")

    def test_value_inventory_uses_cached_yahoo_metric_and_records_its_source(self):
        db = sqlite3.connect(":memory:")
        db.execute(
            "CREATE TABLE value_stock_universe(symbol TEXT,company TEXT,sector TEXT,active INTEGER)"
        )
        db.execute("INSERT INTO value_stock_universe VALUES('ABC','ABC Ltd','Industrials',1)")
        db.execute("CREATE TABLE daily_prices(symbol TEXT,trade_date TEXT,close REAL)")
        db.execute(
            "INSERT INTO daily_prices VALUES('ABC',date('now'),100)"
        )
        ensure_yahoo_schema(db)
        payload = {
            "info": {
                "financialCurrency": "INR",
                "sharesOutstanding": 100_000_000,
                "currentPrice": 100,
                "longName": "ABC Ltd",
            },
            "statements": {
                "ttm_income": statement(
                    ["2025-09-30"],
                    {"Net Income": [1_000_000_000], "EBITDA": [2_000_000_000], "EBIT": [1_500_000_000]},
                ),
                "ttm_cashflow": statement(
                    ["2025-09-30"],
                    {"Operating Cash Flow": [1_000_000_000], "Capital Expenditure": [-200_000_000]},
                ),
                "quarterly_balance": statement(
                    ["2025-09-30", "2024-09-30"],
                    {
                        "Stockholders Equity": [5_000_000_000, 4_000_000_000],
                        "Total Debt": [1_000_000_000, 1_000_000_000],
                        "Cash And Cash Equivalents": [500_000_000, 500_000_000],
                        "Invested Capital": [6_000_000_000, 5_000_000_000],
                        "Total Assets": [8_000_000_000, 7_000_000_000],
                    },
                ),
            },
        }
        db.execute(
            "INSERT INTO yahoo_fundamentals_history VALUES(?,?,?,?,?,?)",
            ("ABC", "ABC.NS", "2026-01-01T00:00:00+00:00", "available",
             json.dumps(payload), "{}"),
        )
        empty_ttm = {"period_end": None, "amounts_crore": {}, "field_sources": {}}
        with (
            patch("market_analytics.value.input_inventory._latest_nse", return_value=({}, {})),
            patch("market_analytics.value.input_inventory._ttm_cash_flows", return_value=(empty_ttm, [])),
            patch("market_analytics.value.input_inventory._ttm_income_statement", return_value=(empty_ttm, [])),
            patch("market_analytics.value.input_inventory._annual_net_income_history", return_value=([], [])),
        ):
            self.assertEqual(rebuild_inventory(db), 1)

        inputs_json, sources_json = db.execute(
            "SELECT inputs_json,sources_json FROM value_metric_input_inventory WHERE symbol='ABC'"
        ).fetchone()
        inputs = json.loads(inputs_json)
        sources = json.loads(sources_json)
        self.assertAlmostEqual(inputs["pe"], 10)
        self.assertEqual(sources["ranking_metrics"]["pe"]["source"], "Yahoo Finance via yfinance")


if __name__ == "__main__":
    unittest.main()
