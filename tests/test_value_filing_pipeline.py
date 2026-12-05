from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from market_analytics.value.filing_discovery import parse_filing_page
from market_analytics.value.filing_downloader import download_filing
from market_analytics.value.filing_store import ensure_schema, persist_inspection, save_discoveries
from market_analytics.value.taxonomy_registry import cache_taxonomy, register_reference, referenced_resources, resolve_taxonomy_tree
from market_analytics.value.xbrl_inspector import XBRLInspectionError, inspect_xbrl


SAMPLE_XBRL = b'''<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"
 xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:ind="https://www.nseindia.com/taxonomy/ind-as/2026-03-31"
 xmlns:co="https://example.com/ACME/2026">
 <link:schemaRef xlink:type="simple" xlink:href="https://nsearchives.nseindia.com/taxonomy/IndAS-2026-03-31.xsd"/>
 <xbrli:context id="duration1"><xbrli:entity><xbrli:identifier scheme="https://www.nseindia.com">INE000A01000</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="ind:BusinessAxis">ind:ServicesMember</xbrldi:explicitMember>
   <xbrldi:typedMember dimension="co:RegionAxis"><co:RegionDomain>India</co:RegionDomain></xbrldi:typedMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2026-04-01</xbrli:startDate><xbrli:endDate>2026-06-30</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="instant1"><xbrli:entity><xbrli:identifier scheme="https://www.nseindia.com">INE000A01000</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:instant>2026-06-30</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:unit id="INR"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
 <ind:Revenue contextRef="duration1" unitRef="INR" decimals="-3">1234</ind:Revenue>
 <co:CustomerMetric contextRef="instant1" unitRef="INR" decimals="0">42</co:CustomerMetric>
</xbrli:xbrl>'''


class FakeResponse:
    def __init__(self, body: bytes, status_code: int = 200, *, chunks=None, headers=None):
        self.content = body
        self.status_code = status_code
        self._chunks = chunks if chunks is not None else [body]
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=8192):
        yield from self._chunks

    def close(self):
        pass


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        next_response = self.responses.pop(0)
        if isinstance(next_response, Exception):
            raise next_response
        return next_response


class ValueFilingPipelineTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        ensure_schema(self.db)

    def tearDown(self):
        self.db.close()

    def filing(self, **changes):
        filing = {
            "symbol": "ACME", "isin": "INE000A01000", "company_name": "Acme Ltd",
            "filing_type": "Integrated Filing - Financials", "reporting_period": "2026-06-30",
            "filing_date": "2026-07-25", "source_url": "https://www.nseindia.com/filings?symbol=ACME",
            "xbrl_url": "https://nsearchives.nseindia.com/files/acme-q1.zip",
            "consolidation": "Consolidated",
        }
        filing.update(changes)
        return filing

    def insert_filing(self, filing=None):
        row = filing or self.filing()
        save_discoveries(self.db, [row])
        return self.db.execute("SELECT filing_id FROM value_filing_registry ORDER BY discovered_at LIMIT 1").fetchone()[0]

    def test_discovery_parses_official_page_rows_and_xbrl_link(self):
        html = '''<table><tr><th>Symbol</th><th>Company Name</th><th>Quarter End Date</th>
          <th>Type of Submission</th><th>Consolidated / Standalone</th><th>XBRL</th>
          <th>Broadcast Date/Time</th><th>Revised Date/Time</th><th>Revision Remarks</th></tr>
          <tr><td>ACME</td><td>Acme Ltd</td><td>30-Jun-2026</td><td>Quarterly</td><td>Consolidated</td>
          <td><a href="/files/acme.zip">XBRL</a></td><td>25-Jul-2026 18:00:00</td><td></td><td></td></tr></table>'''
        result = parse_filing_page(html, "https://www.nseindia.com/companies-listing/corporate-integrated-filing")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["filing_date"], "2026-07-25")
        self.assertEqual(result[0]["xbrl_url"], "https://www.nseindia.com/files/acme.zip")
        self.assertEqual(result[0]["consolidation"], "Consolidated")

    def test_duplicate_filing_and_amendment_are_distinguished(self):
        inserted, duplicates, amendments = save_discoveries(self.db, [self.filing()])
        self.assertEqual((inserted, duplicates, amendments), (1, 0, 0))
        inserted, duplicates, _ = save_discoveries(self.db, [self.filing()])
        self.assertEqual((inserted, duplicates), (0, 1))
        revised = self.filing(xbrl_url="https://nsearchives.nseindia.com/files/acme-revised.zip",
                              revision_date="2026-07-26", revision_remarks="Corrected figures")
        inserted, _, amendments = save_discoveries(self.db, [revised])
        self.assertEqual((inserted, amendments), (1, 1))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM value_filing_registry").fetchone()[0], 2)

    def test_download_preserves_original_and_checksum(self):
        filing_id = self.insert_filing()
        body = b"original xbrl archive bytes"
        headers = {"Content-Length": str(len(body)), "Content-Type": "application/zip",
                   "Content-Disposition": 'attachment; filename="acme-q1.zip"',
                   "ETag": '"abc123"', "Last-Modified": "Sat, 29 Nov 2026 12:00:00 GMT"}
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.filing_downloader.RAW_DIR", Path(temp_dir)):
            result = download_filing(self.db, filing_id, session=FakeSession([FakeResponse(body, headers=headers)]))
            path = Path(temp_dir) / "ACME" / Path(result["path"]).name
            self.assertEqual(result["status"], "DOWNLOADED")
            self.assertEqual(path.read_bytes(), body)
            self.assertEqual(result["sha256"], hashlib.sha256(body).hexdigest())
            self.assertEqual(self.db.execute("SELECT status FROM value_filing_registry").fetchone()[0], "DOWNLOADED")
            metadata = self.db.execute("SELECT original_filename,file_format,file_size,http_content_type,http_etag FROM value_filing_registry").fetchone()
            self.assertEqual(metadata, ("acme-q1.zip", "zip", len(body), "application/zip", '"abc123"'))

    def test_duplicate_document_checksum_reuses_original_path(self):
        first_id = self.insert_filing()
        second = self.filing(xbrl_url="https://nsearchives.nseindia.com/files/acme-copy.zip",
                             reporting_period="2026-09-30")
        save_discoveries(self.db, [second])
        second_id = self.db.execute("SELECT filing_id FROM value_filing_registry WHERE reporting_period='2026-09-30'").fetchone()[0]
        body = b"same original bytes"
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.filing_downloader.RAW_DIR", Path(temp_dir)):
            first_result = download_filing(self.db, first_id, session=FakeSession([FakeResponse(body)]))
            second_result = download_filing(self.db, second_id, session=FakeSession([FakeResponse(body)]))
            self.assertEqual(second_result["duplicate_of"], first_id)
            self.assertEqual(second_result["path"], first_result["path"])
            self.assertEqual(len(list(Path(temp_dir).rglob("*.zip"))), 1)

    def test_download_timeout_retries_and_records_failure(self):
        filing_id = self.insert_filing()
        session = FakeSession([requests.Timeout("one"), requests.Timeout("two")])
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.filing_downloader.RAW_DIR", Path(temp_dir)):
            result = download_filing(self.db, filing_id, retries=2, session=session)
            self.assertEqual(result["status"], "DISCOVERED")
            self.assertEqual(len(session.calls), 2)
            row = self.db.execute("SELECT retry_count,error_message FROM value_filing_registry").fetchone()
            self.assertEqual(row[0], 2)
            self.assertIn("Timeout", row[1])

    def test_download_resumes_partial_response(self):
        filing_id = self.insert_filing()

        class PartialResponse(FakeResponse):
            def iter_content(self, chunk_size=8192):
                yield b"first-"
                raise requests.Timeout("connection interrupted")

        resumed = FakeResponse(b"", status_code=206, chunks=[b"second"],
                               headers={"Content-Range": "bytes 6-11/12", "Content-Length": "6"})
        session = FakeSession([PartialResponse(b""), resumed])
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.filing_downloader.RAW_DIR", Path(temp_dir)):
            result = download_filing(self.db, filing_id, retries=2, session=session)
            self.assertEqual(result["status"], "DOWNLOADED")
            self.assertEqual(session.calls[1][1]["headers"]["Range"], "bytes=6-")
            self.assertEqual((Path(temp_dir) / "ACME" / Path(result["path"]).name).read_bytes(), b"first-second")

    def test_xbrl_inspector_extracts_namespaces_contexts_units_dimensions_and_extensions(self):
        result = inspect_xbrl(SAMPLE_XBRL)
        self.assertIn("https://nsearchives.nseindia.com/taxonomy/IndAS-2026-03-31.xsd", result["schema_refs"])
        self.assertEqual(result["taxonomy_versions"], ["2026-03-31"])
        context = next(ctx for ctx in result["contexts"] if ctx["id"] == "duration1")
        self.assertEqual(context["start_date"], "2026-04-01")
        self.assertEqual(context["end_date"], "2026-06-30")
        self.assertEqual(len(context["dimensions"]), 2)
        revenue = next(fact for fact in result["facts"] if fact["concept"] == "Revenue")
        self.assertEqual(revenue["numeric_value"], 1234)
        self.assertEqual(revenue["unit_measures"], ["iso4217:INR"])
        extension = next(fact for fact in result["facts"] if fact["concept"] == "CustomerMetric")
        self.assertTrue(extension["is_extension"])
        self.assertIn(extension["qname"], result["extension_concepts"])
        self.assertEqual(revenue["entity_identifier"], "INE000A01000")
        self.assertEqual(revenue["precision"], None)

    def test_duplicate_facts_are_reported_and_preserved(self):
        duplicate_xml = SAMPLE_XBRL.replace(
            b"</xbrli:xbrl>",
            b'<ind:Revenue contextRef="duration1" unitRef="INR" decimals="-3">1234</ind:Revenue></xbrli:xbrl>',
        )
        result = inspect_xbrl(duplicate_xml)
        self.assertEqual(result["duplicate_fact_count"], 1)
        revenue_facts = [fact for fact in result["facts"] if fact["concept"] == "Revenue"]
        self.assertEqual(len(revenue_facts), 2)
        self.assertTrue(revenue_facts[1]["is_duplicate"])
        self.assertEqual(revenue_facts[1]["duplicate_of"], 0)

    def test_xbrl_inspector_accepts_named_html_entities_in_xhtml_payload(self):
        payload = SAMPLE_XBRL.replace(
            b">42</co:CustomerMetric>", b">A&mdash;B</co:CustomerMetric>")
        result = inspect_xbrl(payload)
        fact = next(item for item in result["facts"] if item["concept"] == "CustomerMetric")
        self.assertEqual(fact["raw_value"], "A\u2014B")

    def test_xbrl_zip_selects_instance_document_and_malformed_xbrl_is_rejected(self):
        import io
        import zipfile
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("taxonomy.xsd", b"<xs:schema xmlns:xs='http://www.w3.org/2001/XMLSchema'/>")
            archive.writestr("report-instance.xml", SAMPLE_XBRL)
        self.assertEqual(inspect_xbrl(stream.getvalue(), "filing.zip")["document_name"], "report-instance.xml")
        with self.assertRaises(XBRLInspectionError):
            inspect_xbrl(b"<xbrli:xbrl>", "broken.xml")

    def test_missing_schema_reference_stays_awaiting_taxonomy(self):
        filing_id = self.insert_filing()
        inspection = inspect_xbrl(b'''<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance">
          <xbrli:context id="i"><xbrli:entity/><xbrli:period><xbrli:instant>2026-06-30</xbrli:instant></xbrli:period></xbrli:context>
        </xbrli:xbrl>''')
        self.assertEqual(persist_inspection(self.db, filing_id, inspection), "AWAITING_TAXONOMY")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM value_xbrl_fact_staging").fetchone()[0], 0)

    def test_taxonomy_versions_cache_separately_and_references_are_found(self):
        xsd_one = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:ind-as:2025"><xs:include schemaLocation="linkbase.xsd"/></xs:schema>'
        xsd_two = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:ind-as:2026"/>'
        refs = referenced_resources(xsd_one, "https://nsearchives.nseindia.com/taxonomy/2025/main.xsd")
        self.assertIn("https://nsearchives.nseindia.com/taxonomy/2025/linkbase.xsd", refs)
        register_reference(self.db, "https://nsearchives.nseindia.com/taxonomy/IndAS-2025-03-31.xsd")
        register_reference(self.db, "https://nsearchives.nseindia.com/taxonomy/IndAS-2026-03-31.xsd")
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.taxonomy_registry.TAXONOMY_DIR", Path(temp_dir)):
            one = cache_taxonomy(self.db, "https://nsearchives.nseindia.com/taxonomy/IndAS-2025-03-31.xsd",
                                  session=FakeSession([FakeResponse(xsd_one)]))
            two = cache_taxonomy(self.db, "https://nsearchives.nseindia.com/taxonomy/IndAS-2026-03-31.xsd",
                                  session=FakeSession([FakeResponse(xsd_two)]))
            self.assertEqual(one["status"], "RESOLVED")
            self.assertEqual(two["status"], "RESOLVED")
            self.assertNotEqual(one["cache_path"], two["cache_path"])
            cached = cache_taxonomy(self.db, "https://nsearchives.nseindia.com/taxonomy/IndAS-2025-03-31.xsd",
                                    session=FakeSession([]))
            self.assertEqual(cached["cached"], "verified")
        versions = {row[0] for row in self.db.execute("SELECT taxonomy_version FROM value_taxonomy_registry")}
        self.assertEqual(versions, {"2025-03-31", "2026-03-31"})

    def test_taxonomy_registry_resolves_declared_schema_dependencies(self):
        main_url = "https://nsearchives.nseindia.com/taxonomy/main.xsd"
        child_url = "https://nsearchives.nseindia.com/taxonomy/child.xsd"
        main = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:main"><xs:include schemaLocation="child.xsd"/></xs:schema>'
        child = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:child"/>'
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.taxonomy_registry.TAXONOMY_DIR", Path(temp_dir)):
            result = resolve_taxonomy_tree(self.db, [main_url], session=FakeSession([
                FakeResponse(main), FakeResponse(child),
            ]))
        self.assertEqual(result, {"checked": 2, "resolved": 2, "missing": 0, "rejected": 0, "cycles": 0})
        refs = {row[0] for row in self.db.execute("SELECT schema_ref FROM value_taxonomy_registry")}
        self.assertEqual(refs, {main_url, child_url})

    def test_taxonomy_cycle_is_reported_and_missing_dependency_stays_missing(self):
        first_url = "https://nsearchives.nseindia.com/taxonomy/first.xsd"
        second_url = "https://nsearchives.nseindia.com/taxonomy/second.xsd"
        first = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:include schemaLocation="second.xsd"/></xs:schema>'
        second = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:include schemaLocation="first.xsd"/></xs:schema>'
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.taxonomy_registry.TAXONOMY_DIR", Path(temp_dir)):
            result = resolve_taxonomy_tree(self.db, [first_url], session=FakeSession([
                FakeResponse(first), FakeResponse(second),
            ]))
        self.assertEqual(result["cycles"], 1)
        self.assertEqual(result["resolved"], 2)

        root_url = "https://nsearchives.nseindia.com/taxonomy/root.xsd"
        root = b'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:include schemaLocation="missing.xsd"/></xs:schema>'
        with tempfile.TemporaryDirectory() as temp_dir,         patch("market_analytics.value.taxonomy_registry.TAXONOMY_DIR", Path(temp_dir)):
            result = resolve_taxonomy_tree(self.db, [root_url], session=FakeSession([
                FakeResponse(root), requests.HTTPError("404 Not Found"),
            ]))
        self.assertEqual((result["resolved"], result["missing"]), (1, 1))
        status = self.db.execute(
            "SELECT status FROM value_taxonomy_registry WHERE schema_ref=?",
            ("https://nsearchives.nseindia.com/taxonomy/missing.xsd",),
        ).fetchone()[0]
        self.assertEqual(status, "MISSING")

    def test_fact_staging_persists_without_touching_normalized_value_table(self):
        filing_id = self.insert_filing()
        result = inspect_xbrl(SAMPLE_XBRL)
        self.db.execute("CREATE TABLE value_financials (symbol TEXT, revenue REAL)")
        self.db.execute("UPDATE value_filing_registry SET sha256='fixture-checksum' WHERE filing_id=?", (filing_id,))
        for ref in result["schema_refs"]:
            register_reference(self.db, ref)
        self.assertEqual(persist_inspection(self.db, filing_id, result), "AWAITING_TAXONOMY")
        count = self.db.execute("SELECT COUNT(*) FROM value_xbrl_fact_staging").fetchone()[0]
        self.assertEqual(count, 2)
        row = self.db.execute("SELECT qname,entity_identifier,source_sha256,extracted_at,validation_status FROM value_xbrl_fact_staging ORDER BY fact_index LIMIT 1").fetchone()
        self.assertEqual(row[:3], ("{https://www.nseindia.com/taxonomy/ind-as/2026-03-31}Revenue", "INE000A01000", "fixture-checksum"))
        self.assertTrue(row[3])
        self.assertEqual(row[4], "REVIEW")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM value_financials").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT DISTINCT validation_status FROM value_xbrl_fact_staging").fetchone()[0], "REVIEW")


if __name__ == "__main__":
    unittest.main()
