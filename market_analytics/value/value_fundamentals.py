#!/usr/bin/env python3
"""Persist normalized filings, calculate Value ratios, and cross-check Upstox.

This layer deliberately keeps Value data in Value-specific SQLite tables. It
does not write to Momentum tables or the public Pages export.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
INDIA_TZ = ZoneInfo("Asia/Kolkata")
DATABASE = ROOT / "nse_stock_prices.sqlite3"
UPSTOX_BASE = "https://api.upstox.com/v2/fundamentals"
WEIGHTS = {
    "PE": 15, "PB": 10, "EV_EBITDA": 15, "FCF_YIELD": 15,
    "OCF_EV_YIELD": 10, "ROE": 10, "ROCE": 10, "DEBT_EQUITY": 10,
    "EARNINGS_GROWTH": 5,
}
LOWER_BETTER = {"PE", "PB", "EV_EBITDA", "DEBT_EQUITY"}
# A negative valuation multiple or debt/equity ratio usually reflects losses,
# negative book equity, or both. Keep it as a real numeric observation, but do
# not let a very negative number win the "lower is better" percentile.
NEGATIVE_DISTRESS_METRICS = {"PE", "PB", "EV_EBITDA", "DEBT_EQUITY"}
MAX_FILING_AGE_DAYS = 180
FINANCIAL_AMOUNT_FIELDS = {
    "TTM_NET_INCOME", "TTM_EBITDA", "TTM_CFO", "TTM_CAPEX", "TOTAL_EQUITY",
    "AVG_EQUITY", "TOTAL_DEBT", "CASH", "TTM_EBIT", "CAPITAL_EMPLOYED",
    "PREVIOUS_TTM_NET_INCOME",
}
FINANCIAL_SCALE_TO_CRORE = {
    "INR": 1 / 10_000_000,
    "THOUSAND_INR": 1 / 10_000,
    "LAKH_INR": 1 / 100,
    "CRORE_INR": 1.0,
}
SHARE_UNIT_TO_SHARES = {
    "SHARES": 1.0,
    "THOUSAND_SHARES": 1_000.0,
    "LAKH_SHARES": 100_000.0,
    "CRORE_SHARES": 10_000_000.0,
}
MIN_SECTOR_PEERS = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS value_stock_universe (
    symbol TEXT PRIMARY KEY, isin TEXT, company TEXT, sector TEXT,
    active INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS value_financials (
    financial_id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL, sector TEXT NOT NULL, period_end TEXT NOT NULL, filing_date TEXT NOT NULL,
    statement_basis TEXT NOT NULL DEFAULT 'consolidated', source_url TEXT NOT NULL,
    shares REAL, ttm_net_income REAL, ttm_ebitda REAL, ttm_cfo REAL,
    ttm_capex REAL, total_equity REAL, avg_equity REAL, total_debt REAL,
    cash REAL, ttm_ebit REAL, capital_employed REAL,
    previous_ttm_net_income REAL, raw_json TEXT NOT NULL,
    source_filing_id TEXT, source_checksum TEXT,
    provenance_status TEXT NOT NULL DEFAULT 'LEGACY_UNVERIFIED',
    validation_status TEXT NOT NULL DEFAULT 'REVIEW',
    financial_currency TEXT, financial_scale TEXT, shares_unit TEXT, price_currency TEXT,
    unit_validation_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    statement_basis_status TEXT NOT NULL DEFAULT 'REVIEW',
    normalized_at TEXT,
    UNIQUE(symbol, period_end, filing_date, statement_basis, source_url)
);
CREATE INDEX IF NOT EXISTS idx_value_financials_symbol_filing
    ON value_financials(symbol, filing_date DESC, period_end DESC);
CREATE TABLE IF NOT EXISTS value_metric_snapshots (
    snapshot_date TEXT NOT NULL, symbol TEXT NOT NULL, sector TEXT, isin TEXT,
    period_end TEXT NOT NULL, filing_date TEXT NOT NULL, source_url TEXT NOT NULL,
    price REAL, shares REAL, market_cap REAL, enterprise_value REAL,
    pe REAL, pb REAL, ev_ebitda REAL, fcf_yield REAL, ocf_ev_yield REAL,
    roe REAL, roce REAL, debt_equity REAL, earnings_growth REAL,
    metrics_json TEXT NOT NULL,
    source_filing_id TEXT, source_checksum TEXT,
    provenance_status TEXT NOT NULL DEFAULT 'LEGACY_UNVERIFIED',
    validation_status TEXT NOT NULL DEFAULT 'REVIEW',
    financial_currency TEXT, financial_scale TEXT, shares_unit TEXT, price_currency TEXT,
    statement_basis TEXT,
    PRIMARY KEY(snapshot_date, symbol)
);
CREATE TABLE IF NOT EXISTS value_factor_scores (
    snapshot_date TEXT NOT NULL, symbol TEXT NOT NULL, sector TEXT,
    value_score REAL, value_rank INTEGER, data_coverage REAL NOT NULL,
    score_status TEXT NOT NULL, metrics_json TEXT NOT NULL,
    source_filing_id TEXT, source_checksum TEXT, statement_basis TEXT,
    provenance_status TEXT NOT NULL DEFAULT 'LEGACY_UNVERIFIED',
    PRIMARY KEY(snapshot_date, symbol)
);
CREATE INDEX IF NOT EXISTS idx_value_factor_scores_rank
    ON value_factor_scores(snapshot_date, value_rank);
CREATE TABLE IF NOT EXISTS value_upstox_checks (
    checked_at TEXT NOT NULL, symbol TEXT NOT NULL, isin TEXT NOT NULL,
    metric TEXT NOT NULL, filing_value REAL, upstox_value REAL,
    difference_pct REAL, status TEXT NOT NULL, payload_json TEXT NOT NULL,
    error_message TEXT,
    PRIMARY KEY(checked_at, symbol, metric)
);
CREATE TABLE IF NOT EXISTS value_xbrl_mapping_approvals (
    mapping_id TEXT PRIMARY KEY,
    taxonomy_version TEXT NOT NULL,
    qname TEXT NOT NULL,
    normalized_field TEXT NOT NULL,
    unit_measure TEXT NOT NULL,
    statement_basis TEXT NOT NULL,
    derivation_rule TEXT NOT NULL,
    approval_status TEXT NOT NULL DEFAULT 'REVIEW',
    approved_by TEXT,
    approved_at TEXT,
    evidence TEXT,
    context_dimensions_json TEXT NOT NULL DEFAULT '[]',
    context_period_type TEXT,
    context_period_start TEXT,
    normalization_scale TEXT,
    CHECK(approval_status IN ('REVIEW','APPROVED','REJECTED'))
);
CREATE TABLE IF NOT EXISTS value_peer_stats (
    snapshot_date TEXT NOT NULL,
    sector TEXT NOT NULL,
    metric TEXT NOT NULL,
    peer_count INTEGER NOT NULL,
    peer_status TEXT NOT NULL,
    PRIMARY KEY(snapshot_date, sector, metric)
);
CREATE TABLE IF NOT EXISTS value_normalized_filing_staging (
    filing_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    normalized_record_json TEXT NOT NULL,
    validation_status TEXT NOT NULL DEFAULT 'REVIEW',
    validation_errors_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    reviewed_at TEXT,
    FOREIGN KEY(filing_id) REFERENCES value_filing_registry(filing_id)
);
"""

RAW_COLUMNS = {
    "SHARES": "shares", "TTM_NET_INCOME": "ttm_net_income",
    "TTM_EBITDA": "ttm_ebitda", "TTM_CFO": "ttm_cfo",
    "TTM_CAPEX": "ttm_capex", "TOTAL_EQUITY": "total_equity",
    "AVG_EQUITY": "avg_equity", "TOTAL_DEBT": "total_debt", "CASH": "cash",
    "TTM_EBIT": "ttm_ebit", "CAPITAL_EMPLOYED": "capital_employed",
    "PREVIOUS_TTM_NET_INCOME": "previous_ttm_net_income",
}
RATIO_MAP = {
    "P/E": "PE", "PE": "PE", "P/B": "PB", "PB": "PB",
    "EV/EBITDA": "EV_EBITDA", "ROE": "ROE", "ROCE": "ROCE",
}


def load_local_env() -> None:
    """Load simple KEY=VALUE entries without logging or overriding env values."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        if key.strip() and not os.environ.get(key.strip(), "").strip():
            os.environ[key.strip()] = value


def number(value: Any) -> float | None:
    if value is None or str(value).strip().upper() in {"", "-", "NA", "N/A", "NULL"}:
        return None
    try:
        result = float(str(value).strip().replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    from market_analytics.value.filing_store import ensure_schema as ensure_filing_schema
    ensure_filing_schema(db)
    additions = {
        "value_financials": {
            "source_filing_id": "TEXT", "source_checksum": "TEXT",
            "provenance_status": "TEXT NOT NULL DEFAULT 'LEGACY_UNVERIFIED'",
            "validation_status": "TEXT NOT NULL DEFAULT 'REVIEW'",
            "financial_currency": "TEXT", "financial_scale": "TEXT", "shares_unit": "TEXT",
            "price_currency": "TEXT", "unit_validation_status": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
            "statement_basis_status": "TEXT NOT NULL DEFAULT 'REVIEW'", "normalized_at": "TEXT",
        },
        "value_metric_snapshots": {
            "source_filing_id": "TEXT", "source_checksum": "TEXT",
            "provenance_status": "TEXT NOT NULL DEFAULT 'LEGACY_UNVERIFIED'",
            "validation_status": "TEXT NOT NULL DEFAULT 'REVIEW'",
            "financial_currency": "TEXT", "financial_scale": "TEXT", "shares_unit": "TEXT",
            "price_currency": "TEXT", "statement_basis": "TEXT",
        },
        "value_factor_scores": {
            "source_filing_id": "TEXT", "source_checksum": "TEXT", "statement_basis": "TEXT",
            "provenance_status": "TEXT NOT NULL DEFAULT 'LEGACY_UNVERIFIED'",
        },
        "value_upstox_checks": {"error_message": "TEXT"},
        "value_xbrl_mapping_approvals": {
            "context_dimensions_json": "TEXT NOT NULL DEFAULT '[]'",
            "context_period_type": "TEXT", "context_period_start": "TEXT",
            "normalization_scale": "TEXT",
        },
    }
    for table, columns in additions.items():
        existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns.items():
            if name not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


@dataclass
class ImportReport:
    inserted: int = 0
    duplicates: int = 0
    rejected: int = 0
    errors: list[str] = field(default_factory=list)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_document_path(original_path: str) -> Path:
    path = Path(original_path)
    return path if path.is_absolute() else ROOT / path


def _validated_mapping_evidence(db: sqlite3.Connection, row: dict[str, Any],
                                source_facts: dict[str, Any],
                                source_mapping_ids: dict[str, Any],
                                raw_values: dict[str, float | None]) -> None:
    from market_analytics.value.filing_store import ensure_schema as ensure_filing_schema

    ensure_filing_schema(db)
    filing_id = str(row.get("SOURCE_FILING_ID") or "").strip()
    checksum = str(row.get("SOURCE_SHA256") or "").strip().lower()
    if not filing_id or not checksum:
        raise ValueError("verified rows require SOURCE_FILING_ID and SOURCE_SHA256")
    filing = db.execute("""
        SELECT source_url,xbrl_url,reporting_period,filing_date,consolidation,status,
               taxonomy_status,original_path,sha256
        FROM value_filing_registry WHERE filing_id=?
    """, (filing_id,)).fetchone()
    if not filing:
        raise ValueError("source filing is not registered")
    (registered_source, xbrl_url, registered_period, registered_date, registered_basis,
     status, taxonomy_status, original_path, registered_checksum) = filing
    if status != "READY_FOR_MAPPING" or taxonomy_status != "RESOLVED":
        raise ValueError("source filing is not inspected with all taxonomy references resolved")
    if not original_path or not registered_checksum or registered_checksum.lower() != checksum:
        raise ValueError("source filing checksum does not match the registered original")
    source_path = _source_document_path(original_path)
    if not source_path.is_file() or _sha256_file(source_path) != checksum:
        raise ValueError("source filing original is missing or its SHA-256 does not match")
    if str(row.get("SOURCE_URL") or "").strip() not in {registered_source, xbrl_url}:
        raise ValueError("SOURCE_URL does not match the registered filing page or document")
    period_end = str(row.get("PERIOD_END") or "").strip()
    filing_date = str(row.get("FILING_DATE") or "").strip()
    if registered_period and registered_period != period_end:
        raise ValueError("PERIOD_END does not match the registered filing")
    if registered_date and registered_date[:10] != filing_date:
        raise ValueError("FILING_DATE does not match the registered filing")
    basis = str(row.get("STATEMENT_BASIS") or "").strip().lower()
    registry_basis = str(registered_basis or "").strip().lower()
    if basis not in {"consolidated", "standalone"} or registry_basis != basis:
        raise ValueError("statement basis must be explicit and match the registered filing")
    if str(row.get("VALIDATION_STATUS") or "").strip().upper() != "ACCEPTED":
        raise ValueError("verified filing rows must have VALIDATION_STATUS=ACCEPTED")
    taxonomy_versions = {r[0] for r in db.execute(
        "SELECT DISTINCT taxonomy_version FROM value_xbrl_fact_staging "
        "WHERE filing_id=? AND taxonomy_version IS NOT NULL", (filing_id,)
    )}
    if not taxonomy_versions:
        raise ValueError("staged facts have no resolved taxonomy version")

    for key, value in raw_values.items():
        if value is None:
            continue
        mapping_id = str(source_mapping_ids.get(key) or "").strip()
        indexes = source_facts.get(key)
        if not mapping_id or not isinstance(indexes, list) or not indexes:
            raise ValueError(f"{key}: missing approved mapping or source fact indexes")
        mapping = db.execute("""
            SELECT taxonomy_version,qname,normalized_field,unit_measure,statement_basis,
                   derivation_rule,approval_status,context_dimensions_json,approved_by,approved_at,evidence
            FROM value_xbrl_mapping_approvals WHERE mapping_id=?
        """, (mapping_id,)).fetchone()
        if not mapping:
            raise ValueError(f"{key}: mapping {mapping_id} is not registered")
        (taxonomy_version, qname, normalized_field, unit_measure, mapped_basis,
         derivation_rule, approval_status, dimensions_json, approved_by, approved_at, evidence) = mapping
        if (approval_status != "APPROVED" or normalized_field != key
                or mapped_basis != basis or taxonomy_version not in taxonomy_versions):
            raise ValueError(f"{key}: mapping is not approved for this filing basis and taxonomy")
        if not approved_by or not approved_at or not evidence:
            raise ValueError(f"{key}: mapping approval is missing approver, date, or evidence")
        try:
            allowed_dimensions = json.loads(dimensions_json or "[]")
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError(f"{key}: approved mapping has invalid dimension metadata") from error
        if not derivation_rule.strip():
            raise ValueError(f"{key}: approved mapping has no derivation rule")
        if len(set(indexes)) != len(indexes):
            raise ValueError(f"{key}: duplicate source fact indexes")
        mapped_numbers: list[float] = []
        for fact_index in indexes:
            fact = db.execute("""
                SELECT qname,unit_measures_json,dimensions_json,validation_status,
                       source_sha256,taxonomy_version,period_end,instant_date,numeric_value,entity_identifier,
                       is_duplicate
                FROM value_xbrl_fact_staging WHERE filing_id=? AND fact_index=?
            """, (filing_id, int(fact_index))).fetchone()
            if not fact:
                raise ValueError(f"{key}: staged fact index {fact_index} does not exist")
            (fact_qname, units_json, dimensions_fact_json, fact_status, fact_checksum,
             fact_version, fact_end, fact_instant, fact_number, fact_entity, is_duplicate) = fact
            if (fact_qname != qname or fact_status != "ACCEPTED" or fact_checksum != checksum
                    or fact_version != taxonomy_version or fact_number is None or is_duplicate):
                raise ValueError(f"{key}: source fact is not accepted or does not match the approved mapping")
            if filing[1] and fact_entity and fact_entity != filing[1]:
                raise ValueError(f"{key}: source fact entity identifier does not match filing ISIN")
            units = json.loads(units_json or "[]")
            dimensions = json.loads(dimensions_fact_json or "[]")
            if unit_measure not in units:
                raise ValueError(f"{key}: source fact unit does not match its approved mapping")
            if dimensions != allowed_dimensions:
                raise ValueError(f"{key}: source fact dimensions do not match its approved mapping")
            for context_date in (fact_end, fact_instant):
                if context_date and context_date > period_end:
                    raise ValueError(f"{key}: source fact context is after the normalized reporting period")
            mapped_numbers.append(float(fact_number))
        rules = {
            "SINGLE": lambda xs: xs[0] if len(xs) == 1 else None,
            "SUM": lambda xs: sum(xs) if xs else None,
            "MEAN": lambda xs: sum(xs) / len(xs) if xs else None,
            "FIRST_MINUS_REST": lambda xs: xs[0] - sum(xs[1:]) if len(xs) >= 2 else None,
        }
        derived = rules.get(derivation_rule.strip().upper())
        if not derived:
            raise ValueError(f"{key}: unsupported approved derivation rule")
        expected = derived(mapped_numbers)
        if expected is None or value is None or not math.isclose(
            expected, value, rel_tol=1e-9, abs_tol=1e-9
        ):
            raise ValueError(f"{key}: normalized value does not match the approved fact derivation")


def _normalize_units(row: dict[str, Any], raw_values: dict[str, float | None], *,
                     verified: bool) -> tuple[dict[str, float | None], str, str, str, str, str]:
    currency = str(row.get("FINANCIAL_CURRENCY") or "").strip().upper()
    scale = str(row.get("FINANCIAL_SCALE") or "").strip().upper()
    shares_unit = str(row.get("SHARES_UNIT") or "").strip().upper()
    price_currency = str(row.get("PRICE_CURRENCY") or "").strip().upper()
    supplied = any((currency, scale, shares_unit, price_currency))
    if not verified and not supplied:
        # Legacy contract documents INR crore, actual share counts, and NSE prices in INR/share.
        return raw_values, "INR", "CRORE_INR", "SHARES", "INR", "LEGACY_CONTRACT_REVIEW"
    if verified and (not currency or not scale or not shares_unit or not price_currency):
        raise ValueError("verified rows require explicit currency, scale, share unit, and price currency")
    if currency != "INR" or price_currency != "INR":
        raise ValueError("only INR financial statements and INR-per-share prices are supported")
    if scale not in FINANCIAL_SCALE_TO_CRORE:
        raise ValueError(f"unsupported or unknown financial scale: {scale or '(missing)'}")
    if shares_unit not in SHARE_UNIT_TO_SHARES:
        raise ValueError(f"unsupported or unknown share count unit: {shares_unit or '(missing)'}")
    multiplier = FINANCIAL_SCALE_TO_CRORE[scale]
    normalized = {
        key: (value * multiplier if key in FINANCIAL_AMOUNT_FIELDS and value is not None else value)
        for key, value in raw_values.items()
    }
    if normalized.get("SHARES") is not None:
        normalized["SHARES"] *= SHARE_UNIT_TO_SHARES[shares_unit]
    if normalized.get("SHARES") is not None and normalized["SHARES"] <= 0:
        raise ValueError("SHARES must be positive after unit normalization")
    if normalized.get("TTM_CAPEX") is not None and normalized["TTM_CAPEX"] < 0:
        raise ValueError("TTM_CAPEX must be a non-negative outflow amount")
    if normalized.get("TOTAL_DEBT") is not None and normalized["TOTAL_DEBT"] < 0:
        raise ValueError("TOTAL_DEBT cannot be negative")
    if normalized.get("CASH") is not None and normalized["CASH"] < 0:
        raise ValueError("CASH cannot be negative")
    return normalized, currency, scale, shares_unit, price_currency, "VALIDATED"


def _insert_financial_record(db: sqlite3.Connection, row: dict[str, Any], *,
                             allow_verified: bool) -> bool:
    symbol = str(row.get("SYMBOL") or "").strip().upper()
    if not symbol:
        raise ValueError("SYMBOL is required")
    filing_date = str(row.get("FILING_DATE") or "").strip()
    period_end = str(row.get("PERIOD_END") or "").strip()
    source_url = str(row.get("SOURCE_URL") or "").strip()
    if not filing_date or not period_end or not source_url:
        raise ValueError("PERIOD_END, FILING_DATE, and SOURCE_URL are required")
    try:
        date.fromisoformat(filing_date)
        date.fromisoformat(period_end)
    except ValueError as error:
        raise ValueError("PERIOD_END and FILING_DATE must use YYYY-MM-DD") from error
    if period_end > filing_date:
        raise ValueError("PERIOD_END cannot be after FILING_DATE")
    basis_text = str(row.get("STATEMENT_BASIS") or "").strip().lower()
    has_filing_metadata = any(str(row.get(key) or "").strip() for key in (
        "SOURCE_FILING_ID", "SOURCE_SHA256", "SOURCE_MAPPING_IDS", "SOURCE_FACTS"
    ))
    verified = bool(has_filing_metadata)
    if verified and not allow_verified:
        raise ValueError("verified filing rows must use the approved XBRL filing import path")
    if verified and basis_text not in {"consolidated", "standalone"}:
        raise ValueError("verified rows require explicit STATEMENT_BASIS")
    statement_basis = basis_text if basis_text in {"consolidated", "standalone"} else "consolidated"
    sector = str(row.get("SECTOR") or "").strip()
    if not sector:
        raise ValueError("SECTOR is required for sector-relative scoring")
    raw_values: dict[str, float | None] = {}
    for key in RAW_COLUMNS:
        value = number(row.get(key))
        if value is None and str(row.get(key) or "").strip():
            raise ValueError(f"{key} is not a valid finite number")
        raw_values[key] = value
    normalized, currency, scale, shares_unit, price_currency, units_status = _normalize_units(
        row, raw_values, verified=verified
    )

    source_mapping_ids: dict[str, Any] = {}
    source_facts: dict[str, Any] = {}
    if verified:
        try:
            source_mapping_ids = json.loads(str(row.get("SOURCE_MAPPING_IDS") or ""))
            source_facts = json.loads(str(row.get("SOURCE_FACTS") or ""))
        except json.JSONDecodeError as error:
            raise ValueError("SOURCE_MAPPING_IDS and SOURCE_FACTS must be valid JSON") from error
        if not isinstance(source_mapping_ids, dict) or not isinstance(source_facts, dict):
            raise ValueError("SOURCE_MAPPING_IDS and SOURCE_FACTS must be JSON objects")
        _validated_mapping_evidence(db, row, source_facts, source_mapping_ids, raw_values)

    validation_status = "ACCEPTED" if verified else "REVIEW"
    provenance_status = "VERIFIED_XBRL" if verified else "LEGACY_UNVERIFIED"
    basis_status = "EXPLICIT" if verified else "LEGACY_DEFAULT_REVIEW"
    mapping_metadata = {
        "source_mapping_ids": source_mapping_ids,
        "source_facts": source_facts,
        "input_row": row,
        "normalized_values": normalized,
    }
    imported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cursor = db.execute("""
        INSERT INTO value_financials(
            symbol,sector,period_end,filing_date,statement_basis,source_url,
            shares,ttm_net_income,ttm_ebitda,ttm_cfo,ttm_capex,total_equity,avg_equity,
            total_debt,cash,ttm_ebit,capital_employed,previous_ttm_net_income,raw_json,
            source_filing_id,source_checksum,provenance_status,validation_status,
            financial_currency,financial_scale,shares_unit,price_currency,unit_validation_status,
            statement_basis_status,normalized_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(symbol,period_end,filing_date,statement_basis,source_url) DO NOTHING
    """, (
        symbol, sector, period_end, filing_date, statement_basis, source_url,
        *(normalized[key] for key in RAW_COLUMNS),
        json.dumps(mapping_metadata, ensure_ascii=False, sort_keys=True, allow_nan=False),
        str(row.get("SOURCE_FILING_ID") or "").strip() or None,
        str(row.get("SOURCE_SHA256") or "").strip().lower() or None,
        provenance_status, validation_status, currency, scale, shares_unit, price_currency,
        units_status, basis_status, imported_at,
    ))
    if cursor.rowcount != 1:
        return False
    db.execute(
        "INSERT INTO value_stock_universe(symbol,isin,company,sector,updated_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(symbol) DO UPDATE SET isin=COALESCE(excluded.isin,value_stock_universe.isin),"
        "company=COALESCE(excluded.company,value_stock_universe.company),sector=excluded.sector,updated_at=excluded.updated_at",
        (symbol, str(row.get("ISIN") or "").strip() or None,
         str(row.get("COMPANY") or "").strip() or None, sector, imported_at),
    )
    return True


def import_verified_filing_record(db: sqlite3.Connection, row: dict[str, Any]) -> bool:
    """Insert one accepted normalized row only after all filing/mapping gates pass."""
    ensure_schema(db)
    return _insert_financial_record(db, {str(k).upper(): v for k, v in row.items()}, allow_verified=True)


def stage_normalized_filing_record(db: sqlite3.Connection, filing_id: str,
                                   row: dict[str, Any]) -> None:
    """Save a candidate normalized row in SQLite; it remains REVIEW pending validation."""
    ensure_schema(db)
    symbol = str(row.get("SYMBOL") or "").strip().upper()
    if not symbol:
        raise ValueError("SYMBOL is required")
    filing = db.execute(
        "SELECT symbol FROM value_filing_registry WHERE filing_id=?", (filing_id,)
    ).fetchone()
    if not filing:
        raise ValueError(f"Unknown filing ID: {filing_id}")
    if filing[0] and filing[0].upper() != symbol:
        raise ValueError("Candidate symbol does not match registered filing")
    normalized_row = {str(key).strip().upper(): value for key, value in row.items()}
    db.execute("""
        INSERT INTO value_normalized_filing_staging
            (filing_id,symbol,normalized_record_json,validation_status,validation_errors_json,created_at)
        VALUES(?,?,?,'REVIEW','[]',?)
        ON CONFLICT(filing_id) DO UPDATE SET symbol=excluded.symbol,
            normalized_record_json=excluded.normalized_record_json,
            validation_status='REVIEW',validation_errors_json='[]',created_at=excluded.created_at,
            reviewed_at=NULL
    """, (filing_id, symbol, json.dumps(normalized_row, ensure_ascii=False, sort_keys=True), utc_timestamp()))
    db.commit()


def validate_normalized_filing_candidate(db: sqlite3.Connection, filing_id: str) -> tuple[bool, list[str]]:
    """Validate candidate provenance, mappings, facts, units and reporting context."""
    ensure_schema(db)
    row = db.execute(
        "SELECT normalized_record_json FROM value_normalized_filing_staging WHERE filing_id=?",
        (filing_id,),
    ).fetchone()
    if not row:
        raise KeyError(f"No normalized candidate for filing {filing_id}")
    try:
        candidate = json.loads(row[0])
        values = {str(key).upper(): value for key, value in candidate.items()}
        values["SOURCE_FILING_ID"] = filing_id
        numeric = {key: number(values.get(key)) for key in RAW_COLUMNS}
        _validated_mapping_evidence(db, values, json.loads(str(values.get("SOURCE_FACTS") or "")),
                                    json.loads(str(values.get("SOURCE_MAPPING_IDS") or "")), numeric)
        _normalize_units(values, numeric, verified=True)
        errors: list[str] = []
    except (ValueError, TypeError, json.JSONDecodeError, sqlite3.Error) as error:
        errors = [f"{type(error).__name__}: {error}"]
    status = "ACCEPTED" if not errors else "REJECTED"
    db.execute("""
        UPDATE value_normalized_filing_staging SET validation_status=?,validation_errors_json=?,reviewed_at=?
        WHERE filing_id=?
    """, (status, json.dumps(errors), utc_timestamp(), filing_id))
    db.commit()
    return not errors, errors


def promote_accepted_filing_candidates(db: sqlite3.Connection) -> ImportReport:
    """Promote only accepted SQLite candidates; production records retain filing provenance."""
    ensure_schema(db)
    report = ImportReport()
    candidates = db.execute("""
        SELECT filing_id,normalized_record_json FROM value_normalized_filing_staging
        WHERE validation_status='ACCEPTED' ORDER BY created_at,filing_id
    """).fetchall()
    for filing_id, raw_record in candidates:
        db.execute("SAVEPOINT value_candidate")
        try:
            row = json.loads(raw_record)
            row["SOURCE_FILING_ID"] = filing_id
            row["VALIDATION_STATUS"] = "ACCEPTED"
            inserted = import_verified_filing_record(db, row)
            db.execute("RELEASE value_candidate")
            if inserted:
                report.inserted += 1
            else:
                report.duplicates += 1
        except (ValueError, TypeError, sqlite3.Error, json.JSONDecodeError) as error:
            db.execute("ROLLBACK TO value_candidate")
            db.execute("RELEASE value_candidate")
            report.rejected += 1
            report.errors.append(f"{filing_id}: {type(error).__name__}: {error}")
    db.commit()
    return report


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ratio(numerator: float | None, denominator: float | None, *, pct: bool = False,
          positive_denominator: bool = True) -> float | None:
    if numerator is None or denominator is None:
        return None
    if (positive_denominator and denominator <= 0) or (not positive_denominator and denominator == 0):
        return None
    result = numerator / denominator * (100 if pct else 1)
    return result if math.isfinite(result) else None


def calculate_snapshot(db: sqlite3.Connection, as_of: str, *,
                       allow_standalone_fallback: bool = False) -> list[dict[str, Any]]:
    """Calculate existing Value formulas from verified SQLite records only.

    Filing dates on the as-of date are eligible. Accepted consolidated records
    are selected before any standalone record; standalone is only selected when
    explicitly permitted and no accepted consolidated record exists.
    """
    date.fromisoformat(as_of)
    db.row_factory = sqlite3.Row
    rows = db.execute("""
        WITH accepted_consolidated AS (
            SELECT DISTINCT symbol FROM value_financials
            WHERE filing_date<=? AND statement_basis='consolidated'
              AND provenance_status='VERIFIED_XBRL' AND validation_status='ACCEPTED'
              AND unit_validation_status='VALIDATED' AND statement_basis_status='EXPLICIT'
        ), candidates AS (
            SELECT f.*,
                   ROW_NUMBER() OVER (PARTITION BY f.symbol ORDER BY
                       CASE WHEN f.provenance_status='VERIFIED_XBRL'
                                  AND f.validation_status='ACCEPTED'
                                  AND f.unit_validation_status='VALIDATED'
                                  AND f.statement_basis_status='EXPLICIT' THEN 0 ELSE 1 END,
                       CASE WHEN f.statement_basis='consolidated' THEN 0 ELSE 1 END,
                       f.filing_date DESC,f.period_end DESC
                   ) AS filing_order
            FROM value_financials f
            WHERE f.filing_date<=?
              AND (f.statement_basis='consolidated'
                   OR (?=1 AND f.statement_basis='standalone'
                       AND NOT EXISTS (SELECT 1 FROM accepted_consolidated c WHERE c.symbol=f.symbol))
                   OR (f.statement_basis='standalone'
                       AND NOT EXISTS (SELECT 1 FROM accepted_consolidated c WHERE c.symbol=f.symbol)))
        )
        SELECT f.*,u.isin,
               (SELECT p.close FROM daily_prices p WHERE p.symbol=f.symbol AND p.trade_date<=?
                ORDER BY p.trade_date DESC LIMIT 1) AS price
        FROM candidates f LEFT JOIN value_stock_universe u ON u.symbol=f.symbol
        WHERE f.filing_order=1 ORDER BY f.symbol
    """, (as_of, as_of, int(allow_standalone_fallback), as_of)).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        values = dict(row)
        is_verified = (
            values.get("provenance_status") == "VERIFIED_XBRL"
            and values.get("validation_status") == "ACCEPTED"
            and values.get("unit_validation_status") == "VALIDATED"
            and values.get("statement_basis_status") == "EXPLICIT"
            and bool(values.get("source_filing_id")) and bool(values.get("source_checksum"))
        )
        basis_allowed = values.get("statement_basis") == "consolidated" or allow_standalone_fallback
        price, shares = number(values.get("price")), number(values.get("shares"))
        if price is not None and price <= 0:
            price = None
        if not is_verified or not basis_allowed:
            metrics = {key: None for key in WEIGHTS}
            market_cap = enterprise_value = None
            validation_status = "Review"
        else:
            market_cap = ratio(price * shares if price is not None and shares is not None else None, 10_000_000)
            debt, cash = number(values.get("total_debt")), number(values.get("cash"))
            enterprise_value = market_cap + debt - cash if market_cap is not None and debt is not None and cash is not None else None
            net_income = number(values.get("ttm_net_income"))
            previous_income = number(values.get("previous_ttm_net_income"))
            operating_cash, capex = number(values.get("ttm_cfo")), number(values.get("ttm_capex"))
            fcf = operating_cash - capex if operating_cash is not None and capex is not None else None
            metrics = {
                "PE": ratio(market_cap, net_income, positive_denominator=False),
                "PB": ratio(market_cap, number(values.get("total_equity")), positive_denominator=False),
                "EV_EBITDA": ratio(enterprise_value, number(values.get("ttm_ebitda")), positive_denominator=False),
                "FCF_YIELD": ratio(fcf, market_cap, pct=True),
                "OCF_EV_YIELD": ratio(operating_cash, enterprise_value, pct=True, positive_denominator=False),
                "ROE": ratio(net_income, number(values.get("avg_equity")), pct=True, positive_denominator=False),
                "ROCE": ratio(number(values.get("ttm_ebit")), number(values.get("capital_employed")), pct=True, positive_denominator=False),
                "DEBT_EQUITY": ratio(debt, number(values.get("total_equity")), positive_denominator=False),
                "EARNINGS_GROWTH": ratio(
                    net_income - previous_income if net_income is not None and previous_income is not None else None,
                    abs(previous_income) if previous_income is not None and previous_income != 0 else None,
                    pct=True,
                ),
            }
            validation_status = "ACCEPTED"
        record = {
            "snapshot_date": as_of, "symbol": values["symbol"], "sector": values.get("sector"),
            "isin": values.get("isin"), "period_end": values["period_end"],
            "filing_date": values["filing_date"], "source_url": values["source_url"],
            "price": price, "shares": shares, "market_cap": market_cap,
            "enterprise_value": enterprise_value, "metrics": metrics,
            "source_filing_id": values.get("source_filing_id"),
            "source_checksum": values.get("source_checksum"),
            "provenance_status": values.get("provenance_status"),
            "validation_status": validation_status,
            "unit_validation_status": values.get("unit_validation_status"),
            "statement_basis": values.get("statement_basis"),
            "selected_filing_id": values.get("source_filing_id"),
        }
        db.execute("""
            INSERT INTO value_metric_snapshots(
                snapshot_date,symbol,sector,isin,period_end,filing_date,source_url,price,shares,
                market_cap,enterprise_value,pe,pb,ev_ebitda,fcf_yield,ocf_ev_yield,roe,roce,
                debt_equity,earnings_growth,metrics_json,source_filing_id,source_checksum,
                provenance_status,validation_status,financial_currency,financial_scale,shares_unit,
                price_currency,statement_basis
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
                sector=excluded.sector,isin=excluded.isin,period_end=excluded.period_end,
                filing_date=excluded.filing_date,source_url=excluded.source_url,price=excluded.price,
                shares=excluded.shares,market_cap=excluded.market_cap,enterprise_value=excluded.enterprise_value,
                pe=excluded.pe,pb=excluded.pb,ev_ebitda=excluded.ev_ebitda,fcf_yield=excluded.fcf_yield,
                ocf_ev_yield=excluded.ocf_ev_yield,roe=excluded.roe,roce=excluded.roce,
                debt_equity=excluded.debt_equity,earnings_growth=excluded.earnings_growth,
                metrics_json=excluded.metrics_json,source_filing_id=excluded.source_filing_id,
                source_checksum=excluded.source_checksum,provenance_status=excluded.provenance_status,
                validation_status=excluded.validation_status,financial_currency=excluded.financial_currency,
                financial_scale=excluded.financial_scale,shares_unit=excluded.shares_unit,
                price_currency=excluded.price_currency,statement_basis=excluded.statement_basis
        """, (
            as_of, record["symbol"], record["sector"], record["isin"], record["period_end"],
            record["filing_date"], record["source_url"], price, shares, market_cap, enterprise_value,
            *(metrics[key] for key in WEIGHTS), json.dumps(metrics, allow_nan=False),
            record["source_filing_id"], record["source_checksum"], record["provenance_status"],
            validation_status, values.get("financial_currency"), values.get("financial_scale"),
            values.get("shares_unit"), values.get("price_currency"), values.get("statement_basis"),
        ))
        result.append(record)
    return result


def percentile(value: float, peers: list[float], lower_better: bool) -> float:
    if len(peers) < 2:
        score = 50.0
    else:
        less = sum(peer < value for peer in peers)
        equal = sum(peer == value for peer in peers)
        score = 100 * (less + (equal - 1) / 2) / (len(peers) - 1)
    return 100 - score if lower_better else score


def metric_percentile(metric: str, value: float, peers: list[float]) -> float:
    """Score a metric while treating negative valuation ratios as distress.

    Negative PE/PB/EV-to-EBITDA and debt/equity values stay in the data and
    count toward coverage. They receive the bottom score because the negative
    sign represents losses or negative equity, not an unusually cheap multiple
    or favorable leverage. Nonnegative observations are compared with the
    nonnegative peer cohort. Other metrics keep ordinary percentile behavior,
    so negative growth, returns, and yields rank below positive values.
    """
    if metric in NEGATIVE_DISTRESS_METRICS:
        if value < 0:
            return 0.0
        peers = [peer for peer in peers if peer >= 0]
    return percentile(value, peers, metric in LOWER_BETTER)


def score_snapshot(db: sqlite3.Connection, records: list[dict[str, Any]], as_of: str,
                   minimum_coverage: float = 80) -> list[dict[str, Any]]:
    date.fromisoformat(as_of)
    # Banks and diversified financial firms need a separate metric model.
    eligible = [r for r in records if r.get("sector") and
                "financial" not in r["sector"].lower() and "bank" not in r["sector"].lower()]
    valid = [r for r in eligible if r.get("validation_status") == "ACCEPTED"
             and r.get("provenance_status") == "VERIFIED_XBRL"
             and r.get("unit_validation_status") == "VALIDATED"
             and r.get("source_filing_id") and r.get("source_checksum")]
    peers: dict[tuple[str, str], list[float]] = {}
    for row in valid:
        for name in WEIGHTS:
            value = row["metrics"].get(name)
            if value is not None:
                peers.setdefault((row["sector"], name), []).append(float(value))
    db.execute("DELETE FROM value_peer_stats WHERE snapshot_date=?", (as_of,))
    for (sector, metric), values in peers.items():
        db.execute("""
            INSERT INTO value_peer_stats(snapshot_date,sector,metric,peer_count,peer_status)
            VALUES(?,?,?,?,?)
        """, (as_of, sector, metric, len(values),
              "READY" if len(values) >= MIN_SECTOR_PEERS else "INSUFFICIENT"))
    scored: list[dict[str, Any]] = []
    for row in eligible:
        points = coverage = 0.0
        insufficient_metrics: list[str] = []
        verified = row in valid
        for name, weight in WEIGHTS.items():
            value = row["metrics"].get(name)
            group = peers.get((row["sector"], name), [])
            if value is None or not group:
                continue
            if len(group) < MIN_SECTOR_PEERS:
                insufficient_metrics.append(name)
                continue
            points += metric_percentile(name, float(value), group) * weight
            coverage += weight
        score = round(points / coverage, 2) if coverage else None
        filing_age = (date.fromisoformat(as_of) - date.fromisoformat(row["filing_date"])).days
        status = "Review" if not verified else (
            "Stale" if filing_age > MAX_FILING_AGE_DAYS else
            "Incomplete" if coverage < minimum_coverage or insufficient_metrics else "Ready"
        )
        scored.append({**row, "value_score": score, "value_rank": None,
                       "data_coverage": coverage, "score_status": status,
                       "peer_counts": {metric: len(peers.get((row["sector"], metric), [])) for metric in WEIGHTS},
                       "insufficient_peer_metrics": sorted(set(insufficient_metrics))})
    ranked = sorted((r for r in scored if r["score_status"] == "Ready"),
                    key=lambda r: (-float(r["value_score"]), r["symbol"]))
    ranks = {row["symbol"]: index for index, row in enumerate(ranked, 1)}
    for row in scored:
        row["value_rank"] = ranks.get(row["symbol"])
        db.execute("""
            INSERT INTO value_factor_scores(snapshot_date,symbol,sector,value_score,value_rank,data_coverage,score_status,metrics_json,
                source_filing_id,source_checksum,statement_basis,provenance_status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(snapshot_date,symbol) DO UPDATE SET
            sector=excluded.sector,value_score=excluded.value_score,value_rank=excluded.value_rank,
            data_coverage=excluded.data_coverage,score_status=excluded.score_status,metrics_json=excluded.metrics_json,
            source_filing_id=excluded.source_filing_id,source_checksum=excluded.source_checksum,
            statement_basis=excluded.statement_basis,provenance_status=excluded.provenance_status
        """, (as_of, row["symbol"], row["sector"], row["value_score"], row["value_rank"],
              row["data_coverage"], row["score_status"], json.dumps(row["metrics"], allow_nan=False),
              row.get("source_filing_id"), row.get("source_checksum"), row.get("statement_basis"),
              row.get("provenance_status", "LEGACY_UNVERIFIED")))
    return sorted(scored, key=lambda r: (r["value_rank"] is None, r["value_rank"] or 0, r["symbol"]))


def upstox_check(db: sqlite3.Connection, records: list[dict[str, Any]], tolerance_pct: float = 10.0,
                 delay_seconds: float = 0.1) -> tuple[int, int]:
    load_local_env()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Set UPSTOX_ACCESS_TOKEN in the local .env file")
    session = requests.Session()
    session.headers.update({"Accept": "application/json", "Authorization": f"Bearer {token}"})
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = mismatches = 0
    for row in records:
        isin = row.get("isin")
        if not isin:
            continue
        response = session.get(f"{UPSTOX_BASE}/{isin}/key-ratios", timeout=25)
        response.raise_for_status()
        payload = response.json()
        ratios = payload.get("data") or []
        if isinstance(ratios, dict):
            ratios = ratios.get("ratios", ratios)
        mapped: dict[str, float] = {}
        for item in ratios if isinstance(ratios, list) else []:
            metric = RATIO_MAP.get(str(item.get("name", "")).strip().upper()) or RATIO_MAP.get(str(item.get("name", "")).strip())
            if metric:
                value = number(item.get("company_value"))
                if value is not None:
                    mapped[metric] = value
        for metric, up_value in mapped.items():
            our_value = row["metrics"].get(metric)
            difference = (abs(float(our_value) - up_value) / max(abs(up_value), 1e-9) * 100
                          if our_value is not None else None)
            status = "match" if difference is not None and difference <= tolerance_pct else "review"
            mismatches += int(status == "review")
            db.execute("""
                INSERT OR REPLACE INTO value_upstox_checks
                (checked_at,symbol,isin,metric,filing_value,upstox_value,difference_pct,status,payload_json)
                VALUES(?,?,?,?,?,?,?,?,?)
            """, (checked_at, row["symbol"], isin, metric, our_value, up_value, difference,
                  status, json.dumps(item, allow_nan=False)))
            count += 1
        if delay_seconds:
            time.sleep(delay_seconds)
    return count, mismatches


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    today_india = datetime.now(INDIA_TZ).date()
    parser.add_argument("--as-of", default=today_india.isoformat())
    parser.add_argument("--verify-upstox", action="store_true", help="Cross-check supported ratios via Upstox")
    parser.add_argument("--min-coverage", type=float, default=80)
    parser.add_argument("--allow-standalone-fallback", action="store_true",
                        help="Use standalone data only when no accepted consolidated filing exists")
    args = parser.parse_args()
    if args.verify_upstox and args.as_of != today_india.isoformat():
        raise SystemExit("Upstox provides current ratios; cross-check only the current India date.")
    with sqlite3.connect(DATABASE, timeout=30) as db:
        ensure_schema(db)
        promoted = promote_accepted_filing_candidates(db)
        print(f"SQLite filing candidates promoted: {promoted.inserted}; duplicates: {promoted.duplicates}; rejected: {promoted.rejected}.")
        for error in promoted.errors:
            print(error)
        records = calculate_snapshot(db, args.as_of,
                                     allow_standalone_fallback=args.allow_standalone_fallback)
        if not records:
            db.commit()
            print("No filing records are eligible for this as-of date. No Value ranks were saved.")
            return
        ranked = score_snapshot(db, records, args.as_of, args.min_coverage)
        db.commit()
        if args.verify_upstox:
            try:
                verified_records = [row for row in records if row.get("validation_status") == "ACCEPTED"]
                checks, mismatches = upstox_check(db, verified_records)
                db.commit()
                print(f"Upstox checks saved: {checks}; flagged for review: {mismatches}.")
            except Exception as error:
                print(f"Upstox cross-check did not complete ({type(error).__name__}); Value calculation was saved.")
    ranked_count = sum(row.get("value_rank") is not None for row in ranked)
    print(f"Saved {len(ranked)} SQLite score row(s), {ranked_count} ranked stock(s), as of {args.as_of}.")


if __name__ == "__main__":
    main()
