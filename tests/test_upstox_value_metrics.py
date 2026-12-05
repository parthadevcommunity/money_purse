from __future__ import annotations

import sqlite3
import tempfile
import os
import socket
import unittest
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

from market_analytics.value.upstox_value_metrics import (
    calculate_metrics,
    extract_inputs,
    migrate_snapshot_schema,
    _batch_request,
    _chunks,
    _start_or_resume_run,
    COLLECTOR_DDL,
    PersistentRateLimiter,
    refresh_quotes,
    cached_instrument_keys,
)


def fixture_payload():
    return {
        "cash_flow": {
            "type": "consolidated", "units_in": "crore",
            "full_statement": [
                {"particular": "Cash flow from Operations", "history": [
                    {"period": "Mar 2026", "value": 500.0}]},
                {"particular": "Capital Expenditure", "history": [
                    {"period": "Mar 2026", "value": -150.0}]},
                {"particular": "Cash (End of the year)", "history": [
                    {"period": "Mar 2026", "value": 300.0}]},
            ],
        },
        "balance_sheet": {
            "type": "consolidated", "units_in": "crore",
            "full_statement": [
                {"particular": "Total Equity & Liabilities", "history": [
                    {"period": "Mar 2026", "value": 5500.0}]},
                {"particular": "Current Liabilities", "history": [
                    {"period": "Mar 2026", "value": 500.0}]},
                {"particular": "Non-Current Liabilities", "history": [
                    {"period": "Mar 2026", "value": 1000.0}]},
                {"particular": "Total Debt", "history": [
                    {"period": "Mar 2026", "value": 800.0}]},
            ],
        },
    }


class FakeResponse:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code = status
        self.headers = headers or {}
        self.data = data or {"NSE_EQ:AAA": {"instrument_token": "NSE_EQ|INE000A01000", "last_price": 100.0}}
        self.response = self

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"http {self.status_code}", response=self)

    def json(self):
        return {"status": "success", "data": self.data}


class FakeSession:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = list(responses or [FakeResponse()])

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class FakeClock:
    def __init__(self):
        self.value = 100_000.0
        self.sleeps = []

    def now(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += seconds


class UpstoxValueMetricsTests(unittest.TestCase):
    def test_payload_extraction_and_metrics_with_verified_fixture_inputs(self):
        values = extract_inputs(fixture_payload())
        self.assertEqual(values["operating_cash_flow"], 500)
        self.assertEqual(values["capex"], 150)
        self.assertEqual(values["cash"], 300)
        self.assertEqual(values["total_equity"], 4000)
        self.assertEqual(values["total_debt"], 800)
        metrics = calculate_metrics(values, market_price=10, shares_outstanding=5_000_000_000,
                                    total_debt=800, total_equity=4000, cash=300)
        self.assertEqual(metrics["market_cap"], 5000)
        self.assertAlmostEqual(metrics["fcf_yield"], 7)
        self.assertAlmostEqual(metrics["ocf_ev_yield"], 500 / 5500 * 100)
        self.assertEqual(metrics["debt_equity"], 0.2)

    def test_existing_realistic_upstox_payload_has_no_capex_or_debt(self):
        payload = fixture_payload()
        payload["cash_flow"]["full_statement"] = [
            row for row in payload["cash_flow"]["full_statement"]
            if row["particular"] != "Capital Expenditure"
        ]
        payload["balance_sheet"]["full_statement"] = [
            row for row in payload["balance_sheet"]["full_statement"]
            if row["particular"] != "Total Debt"
        ]
        values = extract_inputs(payload)
        self.assertIsNone(values["capex"])
        self.assertIsNone(values["total_debt"])
        self.assertIn("CapEx line not found", values["fcf_yield_reason"])
        self.assertIn("Total debt not found", values["debt_equity_reason"])

    def test_missing_shares_or_inputs_and_negative_cash_flow(self):
        inputs = {"operating_cash_flow": -20, "capex": 5}
        missing_shares = calculate_metrics(inputs, market_price=5, shares_outstanding=None,
                                           total_debt=None, total_equity=20, cash=2)
        self.assertIsNone(missing_shares["market_cap"])
        self.assertIsNone(missing_shares["fcf_yield"])
        complete = calculate_metrics(inputs, market_price=5, shares_outstanding=100_000_000,
                                     total_debt=3, total_equity=20, cash=2)
        self.assertEqual(complete["fcf_yield"], -50)
        self.assertEqual(complete["ocf_ev_yield"], -20 / 51 * 100)

    def test_invalid_denominators_are_not_calculated(self):
        result = calculate_metrics({"operating_cash_flow": 1, "capex": 0},
                                   market_price=0, shares_outstanding=100,
                                   total_debt=0, total_equity=0, cash=0)
        self.assertIsNone(result["fcf_yield"])
        self.assertIsNone(result["ocf_ev_yield"])
        self.assertIsNone(result["debt_equity"])

    def test_inconsistent_periods_and_basis_are_not_combined(self):
        payload = fixture_payload()
        payload["balance_sheet"]["type"] = "standalone"
        payload["balance_sheet"]["full_statement"][0]["history"][0]["period"] = "Mar 2025"
        values = extract_inputs(payload)
        self.assertEqual(values["cash_period"], "Mar 2026")
        self.assertIsNone(values["total_equity"])
        self.assertNotEqual(values["statement_basis"], "")

    def test_capex_sign_is_normalized_and_period_must_match(self):
        payload = fixture_payload()
        payload["cash_flow"]["full_statement"][1]["history"][0]["value"] = 150
        self.assertEqual(extract_inputs(payload)["capex"], 150)
        payload["cash_flow"]["full_statement"][1]["history"][0]["period"] = "Mar 2025"
        self.assertIsNone(extract_inputs(payload)["capex"])

    def test_v3_batch_respects_maximum_and_uses_quotes_endpoint(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 50, "per_minute": 500, "per_30_minutes": 2000})
        session = FakeSession()
        quotes, _ = _batch_request(session, ["NSE_EQ|INE000A01000"], limiter, 1,
                                   sleeper=clock.sleep, jitter=lambda *_: 0)
        self.assertEqual(quotes["NSE_EQ|INE000A01000"]["last_price"], 100)
        self.assertIn("/v3/market-quote/quotes", session.calls[0][0])

    def test_migration_preserves_existing_snapshot_data(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE fundamentals_snapshot (symbol TEXT,sector TEXT,report_period TEXT,"
                       "as_of_date TEXT,source TEXT,pe REAL,PRIMARY KEY(symbol,as_of_date))")
            db.execute("INSERT INTO fundamentals_snapshot VALUES('AAA','Tech','2026','2026-11-30','legacy',12)")
            migrate_snapshot_schema(db)
            migrate_snapshot_schema(db)
            row = db.execute("SELECT symbol,pe,market_price,fcf_yield_reason FROM fundamentals_snapshot").fetchone()
            self.assertEqual(row, ("AAA", 12, None, None))

    def test_500_instruments_fit_one_batch(self):
        self.assertEqual([len(b) for b in _chunks([(f"K{i}", f"S{i}") for i in range(500)])], [500])

    def test_501_instruments_split_into_two_batches(self):
        self.assertEqual([len(b) for b in _chunks([(f"K{i}", f"S{i}") for i in range(501)])], [500, 1])

    def test_5000_instruments_split_into_ten_batches(self):
        self.assertEqual([len(b) for b in _chunks([(f"K{i}", f"S{i}") for i in range(5000)])], [500] * 10)

    def _limiter(self, clock, limits):
        db = sqlite3.connect(":memory:")
        db.executescript(COLLECTOR_DDL)
        return db, PersistentRateLimiter(db, limits=limits, clock=clock.now, sleeper=clock.sleep)

    def test_rate_limit_per_second_is_reserved_across_calls(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 2, "per_minute": 500, "per_30_minutes": 2000})
        [limiter.reserve() for _ in range(3)]
        self.assertGreaterEqual(clock.sleeps[-1], 1)

    def test_rate_limit_per_minute_is_enforced(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 50, "per_minute": 2, "per_30_minutes": 2000})
        [limiter.reserve() for _ in range(3)]
        self.assertGreaterEqual(clock.sleeps[-1], 60)

    def test_rolling_thirty_minute_limit_is_enforced(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 50, "per_minute": 500, "per_30_minutes": 2})
        [limiter.reserve() for _ in range(3)]
        self.assertGreaterEqual(clock.sleeps[-1], 1800)

    def test_429_respects_retry_after(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 50, "per_minute": 500, "per_30_minutes": 2000})
        session = FakeSession([FakeResponse(429, headers={"Retry-After": "3"}), FakeResponse()])
        quotes, _ = _batch_request(session, ["NSE_EQ|INE000A01000"], limiter, 1,
                                   max_retries=1, sleeper=clock.sleep, jitter=lambda *_: 0)
        self.assertEqual(len(quotes), 1)
        self.assertEqual(clock.sleeps, [3])

    def test_temporary_server_error_retries_with_backoff(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 50, "per_minute": 500, "per_30_minutes": 2000})
        session = FakeSession([FakeResponse(503), FakeResponse()])
        _batch_request(session, ["K"], limiter, 1, max_retries=1,
                       sleeper=clock.sleep, jitter=lambda *_: 0)
        self.assertEqual(clock.sleeps, [0.5])

    def test_permanent_invalid_instrument_is_not_retried(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 50, "per_minute": 500, "per_30_minutes": 2000})
        session = FakeSession([FakeResponse(400)])
        with self.assertRaises(Exception):
            _batch_request(session, ["BAD"], limiter, 1, max_retries=5,
                           sleeper=clock.sleep, jitter=lambda *_: 0)
        self.assertEqual(len(session.calls), 1)

    def test_duplicate_instrument_keys_are_removed(self):
        batches = _chunks([("K1", "A"), ("K1", "A2"), ("K2", "B"), ("", "C")])
        self.assertEqual(sum(map(len, batches)), 2)

    def test_missing_quotes_can_be_accounted_for_without_batch_exception(self):
        clock = FakeClock(); db, limiter = self._limiter(clock, {"per_second": 50, "per_minute": 500, "per_30_minutes": 2000})
        session = FakeSession([FakeResponse(data={})])
        quotes, _ = _batch_request(session, ["MISSING"], limiter, 1,
                                   sleeper=clock.sleep, jitter=lambda *_: 0)
        self.assertNotIn("MISSING", quotes)

    def test_interrupted_run_resumes_and_preserves_batch_rows(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript(COLLECTOR_DDL)
            yesterday = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
            db.execute("INSERT INTO upstox_quote_collection_runs(started_at,heartbeat_at,collection_date,host,pid,status) "
                       "VALUES('old','old',?,?,99999999,'running')", (yesterday, socket.gethostname()))
            db.commit()
            run_id = _start_or_resume_run(db, yesterday)
            self.assertEqual(run_id, 1)
            self.assertEqual(db.execute("SELECT status FROM upstox_quote_collection_runs WHERE run_id=1").fetchone()[0], "running")

    def test_concurrent_job_is_rejected(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript(COLLECTOR_DDL)
            today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
            _start_or_resume_run(db, today)
            with self.assertRaises(RuntimeError):
                _start_or_resume_run(db, today)

    def test_duplicate_market_quote_snapshot_is_ignored(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript(COLLECTOR_DDL)
            values = ("K", "AAA", "ISIN", 10.0, "2026-11-30T10:00:00+05:30", "now", "V3", 1, 1, "{}")
            statement = ("INSERT OR IGNORE INTO upstox_market_quote_snapshots "
                         "(instrument_key,symbol,isin,last_price,market_data_timestamp,collection_timestamp,source,"
                         "collection_run_id,batch_number,response_json) VALUES(?,?,?,?,?,?,?,?,?,?)")
            db.execute(statement, values); db.execute(statement, values)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM upstox_market_quote_snapshots").fetchone()[0], 1)

    def test_dry_run_estimates_batches_without_upstox_access(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "test.sqlite3"
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE upstox_fundamentals_history(snapshot_date TEXT,symbol TEXT,isin TEXT,sector TEXT,"
                           "pe REAL,pb REAL,ev_ebitda REAL,roe REAL,roce REAL,earnings_growth REAL,raw_payload_json TEXT)")
                for n in range(1001):
                    db.execute("INSERT INTO upstox_fundamentals_history VALUES('2026-11-27',?,?, '',NULL,NULL,NULL,NULL,NULL,NULL,'{}')",
                               (f'S{n}', f'ISIN{n}'))
            result = refresh_quotes(str(db_path), dry_run=True)
            self.assertEqual(result["total_batches"], 3)
            self.assertEqual(result["estimated_api_requests"], 3)
            self.assertFalse(result["master_cached"])

    def test_cached_master_prevents_redundant_download_with_unmapped_rows(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript(COLLECTOR_DDL)
            now = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds")
            db.execute("INSERT INTO upstox_instrument_master VALUES('K','ISIN1','AAA','Company',?)", (now,))
            db.execute("INSERT INTO upstox_instrument_master_metadata VALUES('NSE_EQ',?,'cached')", (now,))
            class NoNetwork:
                def get(self, *_args, **_kwargs):
                    raise AssertionError("fresh cached master should be reused")
            result = cached_instrument_keys(db, NoNetwork(), {"ISIN1": ("AAA", "Company"),
                                                                  "ISIN2": ("BBB", "Company")})
            self.assertEqual(result, {"ISIN1": "K"})

    def test_completed_daily_run_is_skipped_without_another_api_call(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "complete.sqlite3"
            today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE upstox_fundamentals_history(snapshot_date TEXT,symbol TEXT,isin TEXT,sector TEXT,"
                           "pe REAL,pb REAL,ev_ebitda REAL,roe REAL,roce REAL,earnings_growth REAL,raw_payload_json TEXT)")
                db.execute("INSERT INTO upstox_fundamentals_history VALUES('2026-11-27','AAA','ISIN1','',NULL,NULL,NULL,NULL,NULL,NULL,'{}')")
                db.executescript(COLLECTOR_DDL)
                db.execute("INSERT INTO upstox_quote_collection_runs(started_at,heartbeat_at,collection_date,host,pid,status,summary_json) "
                           "VALUES('now','now',?,'test',1,'complete','{\"api_requests_consumed\":2}')", (today,))
            result = refresh_quotes(str(db_path))
            self.assertTrue(result["skipped"])
            self.assertEqual(result["api_requests_consumed"], 2)


if __name__ == "__main__":
    unittest.main()
