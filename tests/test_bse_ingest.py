from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from market_analytics.value.bse_filings import (
    _row_candidates,
    ensure_parse_schema,
    stage_reviewed_facts,
)
from market_analytics.value.filing_downloader import download_filing
from market_analytics.value.filing_store import ensure_schema
from market_analytics.value.input_inventory import ensure_schema as ensure_inventory_schema


class _Response:
    def __init__(self, body: bytes = b"", status_code: int = 200, headers=None):
        self.content = body
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = [body]

    def raise_for_status(self):
        if self.status_code >= 400:
            error = requests.HTTPError(f"HTTP {self.status_code}")
            error.response = self
            raise error

    def iter_content(self, chunk_size=8192):
        yield from self._chunks

    def close(self):
        pass


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return self.responses.pop(0)


BSE_URL = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/580d7055-a704-49a7-bd38-f8b4a5d2af52.pdf"


def reviewed_fact(**changes):
    fact = {
        "filing_id": "F1",
        "period_end": "2025-03-31",
        "metric": "REVENUE",
        "value": 1234.5,
        "statement_basis": "CONSOLIDATED",
        "currency": "INR",
        "source_scale": "CRORE",
        "audit_status": "AUDITED",
        "source_label": "Revenue from operations",
        "reviewed_by": "reviewer",
        "verification_note": "Checked against the consolidated results table",
        "raw_values": {"line": "Revenue from operations 1,234.5"},
    }
    fact.update(changes)
    return fact


class BseExtractionTests(unittest.TestCase):
    def test_column_layout_values_attach_to_the_label(self):
        text = (
            "Statement of Standalone Financial Results\n"
            "Revenue from operations\n"
            "19.26\n"
            "23.02\n"
            "566.12\n"
            "Other expenses\n"
            "1.47\n"
        )
        rows = _row_candidates(text)
        by_label = {row["label_and_raw_line"]: row for row in rows}
        revenue = by_label["Revenue from operations"]
        self.assertEqual(revenue["numeric_tokens"], ["19.26", "23.02", "566.12"])
        self.assertEqual(revenue["numbers_source"], "following_lines")

    def test_same_line_numbers_still_reported(self):
        rows = _row_candidates("Total expenses 1,234.5 987.6")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["numeric_tokens"], ["1234.5", "987.6"])
        self.assertEqual(rows[0]["numbers_source"], "same_line")


class BseDownloadTests(unittest.TestCase):
    def test_attach_live_404_retries_the_archive_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "test.sqlite3"
            db = sqlite3.connect(database)
            ensure_schema(db)
            db.execute(
                "INSERT INTO value_filing_registry("
                "filing_id,symbol,filing_type,source_url,xbrl_url,status,discovered_at) "
                "VALUES('F1','ACME','BSE Financial Results',?,?,'DISCOVERED','2026-01-01')",
                (BSE_URL, ""),
            )
            db.commit()
            body = b"%PDF-1.4 extracted annual results"
            session = _Session([
                _Response(b"not found", status_code=404),
                _Response(body, headers={"Content-Length": str(len(body))}),
            ])
            with patch("market_analytics.value.filing_downloader.BSE_RAW_DIR",
                       Path(temp_dir) / "raw"):
                result = download_filing(db, "F1", session=session)
            stored = Path(temp_dir) / "raw" / "ACME" / Path(result["path"]).name
            self.assertEqual(result["status"], "DOWNLOADED")
            self.assertEqual(len(session.calls), 2)
            self.assertIn("/AttachLive/", session.calls[0])
            self.assertIn("/AttachHis/", session.calls[1])
            self.assertEqual(stored.read_bytes(), body)
            db.close()


class BseStagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "test.sqlite3"
        db = sqlite3.connect(self.database)
        ensure_schema(db)
        ensure_parse_schema(db)
        ensure_inventory_schema(db)
        db.execute(
            "INSERT INTO value_filing_registry("
            "filing_id,symbol,filing_type,source_url,status,discovered_at,reporting_period) "
            "VALUES('F1','ACME','BSE Financial Results',?,'INSPECTED','2026-01-01','2025-03-31')",
            (BSE_URL,),
        )
        db.execute(
            "INSERT INTO value_bse_pdf_extractions("
            "filing_id,parser_version,page_count,extracted_text,candidates_json,parse_status,parsed_at) "
            "VALUES('F1','v1',1,'text','{}','REVIEW_REQUIRED','2026-01-01')"
        )
        db.commit()
        db.close()

    def tearDown(self):
        self.temp.cleanup()

    def stage(self, facts):
        path = Path(self.temp.name) / "facts.json"
        path.write_text(json.dumps(facts), encoding="utf-8")
        return stage_reviewed_facts(self.database, path)

    def test_statement_facts_are_accepted_for_growth(self):
        facts = [
            reviewed_fact(metric="REVENUE", value=1234.5),
            reviewed_fact(metric="PAT", value=123.4),
            reviewed_fact(metric="EBITDA", value=210.0),
            reviewed_fact(metric="TOTAL_DEBT", value=400.0),
            reviewed_fact(metric="TOTAL_EQUITY", value=800.0),
        ]
        self.assertEqual(self.stage(facts), 5)

        with sqlite3.connect(self.database) as db:
            rows = db.execute(
                "SELECT metric,status,statement_basis,source_scale "
                "FROM value_external_financial_facts ORDER BY metric"
            ).fetchall()
        self.assertEqual([row[0] for row in rows],
                         ["EBITDA", "PAT", "REVENUE", "TOTAL_DEBT", "TOTAL_EQUITY"])
        self.assertTrue(all(row[1] == "VERIFIED" for row in rows))
        self.assertTrue(all(row[2] == "CONSOLIDATED" for row in rows))

    def test_unknown_metric_is_rejected(self):
        with self.assertRaises(ValueError):
            self.stage([reviewed_fact(metric="GOODWILL")])


if __name__ == "__main__":
    unittest.main()
