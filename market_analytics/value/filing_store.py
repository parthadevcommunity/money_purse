"""Persistence for the isolated NSE filing discovery and XBRL inspection layer."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS value_filing_registry (
    filing_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    isin TEXT,
    company_name TEXT,
    announcement_subject TEXT,
    filing_type TEXT NOT NULL,
    reporting_period TEXT,
    filing_date TEXT,
    source_url TEXT NOT NULL,
    xbrl_url TEXT,
    revision_date TEXT,
    revision_remarks TEXT,
    consolidation TEXT,
    is_amendment INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'DISCOVERED',
    original_path TEXT,
    sha256 TEXT,
    original_filename TEXT,
    file_format TEXT,
    file_size INTEGER,
    http_status INTEGER,
    http_content_type TEXT,
    http_content_length INTEGER,
    http_etag TEXT,
    http_last_modified TEXT,
    http_final_url TEXT,
    duplicate_of TEXT,
    discovered_at TEXT NOT NULL,
    downloaded_at TEXT,
    inspected_at TEXT,
    taxonomy_status TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_value_filing_registry_symbol_period
    ON value_filing_registry(symbol, reporting_period, filing_date);
CREATE INDEX IF NOT EXISTS idx_value_filing_registry_status
    ON value_filing_registry(status, filing_date);
CREATE TABLE IF NOT EXISTS value_taxonomy_registry (
    schema_ref TEXT PRIMARY KEY,
    taxonomy_version TEXT,
    namespace TEXT,
    source_url TEXT,
    cache_path TEXT,
    sha256 TEXT,
    status TEXT NOT NULL,
    last_checked_at TEXT,
    error_message TEXT
);
CREATE TABLE IF NOT EXISTS value_xbrl_fact_staging (
    filing_id TEXT NOT NULL,
    fact_index INTEGER NOT NULL,
    namespace TEXT,
    concept TEXT NOT NULL,
    qname TEXT,
    context_id TEXT,
    entity_identifier TEXT,
    period_start TEXT,
    period_end TEXT,
    instant_date TEXT,
    unit_id TEXT,
    unit_measures_json TEXT,
    raw_value TEXT,
    numeric_value REAL,
    precision TEXT,
    dimensions_json TEXT NOT NULL,
    decimals TEXT,
    scale TEXT,
    is_extension INTEGER NOT NULL DEFAULT 0,
    is_duplicate INTEGER NOT NULL DEFAULT 0,
    taxonomy_version TEXT,
    source_sha256 TEXT,
    extracted_at TEXT,
    validation_status TEXT NOT NULL DEFAULT 'REVIEW',
    PRIMARY KEY(filing_id, fact_index),
    FOREIGN KEY(filing_id) REFERENCES value_filing_registry(filing_id)
);
CREATE INDEX IF NOT EXISTS idx_value_xbrl_fact_concept_period
    ON value_xbrl_fact_staging(concept, period_end, instant_date);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    # Additive migration for pilot databases created by earlier collector versions.
    additions = {
        "value_filing_registry": {
            "original_filename": "TEXT", "file_format": "TEXT", "file_size": "INTEGER",
            "http_status": "INTEGER", "http_content_type": "TEXT", "http_content_length": "INTEGER",
            "http_etag": "TEXT", "http_last_modified": "TEXT", "http_final_url": "TEXT",
            "announcement_subject": "TEXT",
        },
        "value_xbrl_fact_staging": {
            "qname": "TEXT", "entity_identifier": "TEXT", "precision": "TEXT",
            "is_duplicate": "INTEGER NOT NULL DEFAULT 0", "duplicate_of": "INTEGER",
            "taxonomy_version": "TEXT",
            "source_sha256": "TEXT", "extracted_at": "TEXT",
        },
    }
    for table, columns in additions.items():
        existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns.items():
            if name not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def make_filing_id(filing: dict[str, Any]) -> str:
    stable = "|".join(str(filing.get(key) or "") for key in (
        "symbol", "filing_type", "reporting_period", "filing_date"
    ))
    stable += "|" + str(filing.get("document_url") or filing.get("xbrl_url")
                         or filing.get("source_url") or "")
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


def save_discoveries(db: sqlite3.Connection, filings: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Save filing metadata and identify duplicates and amendments without replacing originals."""
    ensure_schema(db)
    inserted = duplicate_count = amended_count = 0
    for filing in filings:
        filing_id = filing.get("filing_id") or make_filing_id(filing)
        symbol = str(filing.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        filing_type = str(filing.get("filing_type") or "Integrated Filing - Financials").strip()
        xbrl_url = str(filing.get("xbrl_url") or "").strip() or None
        source_url = str(filing.get("document_url") or filing.get("source_url") or "")
        period = str(filing.get("reporting_period") or "").strip() or None
        existing = db.execute(
            "SELECT filing_id FROM value_filing_registry WHERE filing_id=?", (filing_id,)
        ).fetchone()
        if existing:
            duplicate_count += 1
            continue
        previous = None
        if period:
            previous = db.execute(
                "SELECT filing_id,xbrl_url FROM value_filing_registry "
                "WHERE symbol=? AND filing_type=? AND reporting_period=? "
                "ORDER BY COALESCE(revision_date,filing_date) DESC LIMIT 1",
                (symbol, filing_type, period),
            ).fetchone()
        has_revision = bool(filing.get("revision_date") or filing.get("revision_remarks"))
        amended = bool(has_revision or (previous and xbrl_url and previous[1] != xbrl_url))
        db.execute("""
            INSERT INTO value_filing_registry(
                filing_id,symbol,isin,company_name,announcement_subject,filing_type,reporting_period,filing_date,
                source_url,xbrl_url,revision_date,revision_remarks,consolidation,is_amendment,status,discovered_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'DISCOVERED',?)
        """, (
            filing_id, symbol, filing.get("isin"), filing.get("company_name"),
            filing.get("announcement_subject"), filing_type, period,
            filing.get("filing_date"), source_url, xbrl_url,
            filing.get("revision_date"), filing.get("revision_remarks"), filing.get("consolidation"),
            int(amended), utc_now(),
        ))
        inserted += 1
        amended_count += int(amended)
    return inserted, duplicate_count, amended_count


def persist_inspection(db: sqlite3.Connection, filing_id: str, inspection: dict[str, Any]) -> str:
    """Replace staged facts for a rerun; never writes the normalized financial table."""
    ensure_schema(db)
    db.execute("DELETE FROM value_xbrl_fact_staging WHERE filing_id=?", (filing_id,))
    facts = inspection.get("facts", [])
    filing_metadata = db.execute(
        "SELECT sha256 FROM value_filing_registry WHERE filing_id=?", (filing_id,)
    ).fetchone()
    source_sha256 = filing_metadata[0] if filing_metadata else None
    taxonomy_versions = inspection.get("taxonomy_versions", [])
    taxonomy_version = taxonomy_versions[0] if len(taxonomy_versions) == 1 else None
    for index, fact in enumerate(facts):
        db.execute("""
            INSERT INTO value_xbrl_fact_staging(
                filing_id,fact_index,namespace,concept,qname,context_id,entity_identifier,period_start,
                period_end,instant_date,unit_id,unit_measures_json,raw_value,numeric_value,decimals,
                precision,scale,dimensions_json,is_extension,is_duplicate,duplicate_of,taxonomy_version,source_sha256,
                extracted_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            filing_id, index, fact.get("namespace"), fact["concept"], fact.get("qname"),
            fact.get("context_id"), fact.get("entity_identifier"), fact.get("period_start"),
            fact.get("period_end"), fact.get("instant_date"),
            fact.get("unit_id"), json.dumps(fact.get("unit_measures", [])), fact.get("raw_value"),
            fact.get("numeric_value"), fact.get("decimals"), fact.get("precision"), fact.get("scale"),
            json.dumps(fact.get("dimensions", [])), int(bool(fact.get("is_extension"))),
            int(bool(fact.get("is_duplicate"))), fact.get("duplicate_of"),
            fact.get("taxonomy_version") or taxonomy_version,
            source_sha256, utc_now(),
        ))
    filing = db.execute("SELECT source_url FROM value_filing_registry WHERE filing_id=?", (filing_id,)).fetchone()
    base_url = filing[0] if filing else ""
    from urllib.parse import urljoin
    refs = [urljoin(base_url, ref) for ref in inspection.get("schema_refs", [])]
    resolved = {row[0] for row in db.execute(
        "SELECT schema_ref FROM value_taxonomy_registry WHERE status='RESOLVED'"
    )}
    missing = [ref for ref in refs if ref not in resolved]
    status = "AWAITING_TAXONOMY" if missing else (
        "READY_FOR_MAPPING" if refs else "AWAITING_TAXONOMY"
    )
    db.execute("""
        UPDATE value_filing_registry SET status=?,inspected_at=?,taxonomy_status=?,error_message=?
        WHERE filing_id=?
    """, (status, utc_now(), "MISSING" if missing or not refs else "RESOLVED",
          "No XBRL schema reference found" if not refs else None, filing_id))
    return status
