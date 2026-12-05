"""Build SQLite Value financial candidates from explicitly approved XBRL mappings.

No concept labels or financial meanings are guessed here. A person must record
and approve each taxonomy QName, unit, dimensions, basis, period kind and
deterministic derivation rule in ``value_xbrl_mapping_approvals`` first.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from typing import Any

from market_analytics import PROJECT_ROOT
from market_analytics.value.value_fundamentals import RAW_COLUMNS, ensure_schema, stage_normalized_filing_record


SUPPORTED_DERIVATIONS = {"SINGLE", "SUM", "MEAN", "FIRST_MINUS_REST"}


def _period_date(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        for fmt in ("%b %Y", "%B %Y"):
            try:
                parsed = datetime.strptime(value, fmt)
                if fmt == "%b %Y" or fmt == "%B %Y":
                    return date(parsed.year, parsed.month, 1).isoformat()
            except ValueError:
                continue
    return None


def _derive(rule: str, values: list[float]) -> float:
    rule = rule.strip().upper()
    if rule not in SUPPORTED_DERIVATIONS:
        raise ValueError(f"Unsupported approved derivation rule: {rule}")
    if rule == "SINGLE":
        if len(values) != 1:
            raise ValueError(f"SINGLE requires one matching fact, found {len(values)}")
        return values[0]
    if not values:
        raise ValueError(f"{rule} requires at least one matching fact")
    if rule == "SUM":
        return sum(values)
    if rule == "MEAN":
        return sum(values) / len(values)
    if rule == "FIRST_MINUS_REST":
        if len(values) < 2:
            raise ValueError("FIRST_MINUS_REST requires at least two matching facts")
        return values[0] - sum(values[1:])
    raise AssertionError("unreachable derivation")


def build_candidate_from_staged_filing(db: sqlite3.Connection, filing_id: str, *,
                                       sector: str, isin: str | None = None) -> dict[str, Any]:
    """Resolve one filing using approved DB mappings and stage the normalized candidate.

    Facts must already be explicitly ACCEPTED, and mapping approvals must be
    version-, period-, unit-, dimension-, and basis-specific. This function
    never changes the approval status of either facts or mappings.
    """
    ensure_schema(db)
    filing = db.execute("""
        SELECT symbol,isin,reporting_period,filing_date,source_url,xbrl_url,
               consolidation,status,taxonomy_status,original_path,sha256
        FROM value_filing_registry WHERE filing_id=?
    """, (filing_id,)).fetchone()
    if not filing:
        raise KeyError(f"Unknown filing ID: {filing_id}")
    (symbol, registry_isin, reporting_period, filing_date, source_url, xbrl_url,
     consolidation, filing_status, taxonomy_status, original_path, checksum) = filing
    if filing_status != "READY_FOR_MAPPING" or taxonomy_status != "RESOLVED":
        raise ValueError("Filing must be inspected and have all taxonomy dependencies resolved")
    if not original_path or not checksum:
        raise ValueError("Filing original and SHA-256 must be recorded before normalization")
    basis_raw = (consolidation or "").strip().lower()
    if "consolidated" in basis_raw:
        basis = "consolidated"
    elif "standalone" in basis_raw:
        basis = "standalone"
    else:
        raise ValueError("Filing statement basis is not explicitly identified")
    end_date = _period_date(reporting_period)
    if not end_date:
        raise ValueError("Filing reporting period is not a supported explicit date")

    versions = [row[0] for row in db.execute("""
        SELECT DISTINCT taxonomy_version FROM value_xbrl_fact_staging
        WHERE filing_id=? AND taxonomy_version IS NOT NULL
    """, (filing_id,))]
    if len(versions) != 1:
        raise ValueError(f"Expected one taxonomy version in staged filing facts; found {len(versions)}")
    taxonomy_version = versions[0]
    units_by_field: dict[str, set[str]] = {}
    derived: dict[str, float | None] = {field: None for field in RAW_COLUMNS}
    mapping_ids: dict[str, str] = {}
    source_facts: dict[str, list[int]] = {}
    fact_values_for_audit: dict[str, list[dict[str, Any]]] = {}
    missing: list[str] = []

    for normalized_field in RAW_COLUMNS:
        mappings = db.execute("""
            SELECT mapping_id,qname,unit_measure,statement_basis,derivation_rule,
                   context_dimensions_json,context_period_type,context_period_start,normalization_scale
            FROM value_xbrl_mapping_approvals
            WHERE taxonomy_version=? AND normalized_field=? AND approval_status='APPROVED'
            ORDER BY mapping_id
        """, (taxonomy_version, normalized_field)).fetchall()
        mappings = [mapping for mapping in mappings if mapping[3] == basis]
        if not mappings:
            missing.append(normalized_field)
            continue
        if len(mappings) != 1:
            raise ValueError(f"{normalized_field}: expected one approved mapping for this taxonomy and basis")
        (mapping_id, qname, unit_measure, _, derivation_rule, dimensions_json,
         period_type, period_start_expected, normalization_scale) = mappings[0]
        if derivation_rule not in SUPPORTED_DERIVATIONS:
            raise ValueError(f"{normalized_field}: unsupported derivation rule {derivation_rule}")
        if normalized_field in RAW_COLUMNS and normalized_field != "SHARES":
            if normalization_scale not in {"INR", "THOUSAND_INR", "LAKH_INR", "CRORE_INR"}:
                raise ValueError(f"{normalized_field}: mapping has unknown financial scale")
        elif normalized_field == "SHARES" and normalization_scale not in {
            "SHARES", "THOUSAND_SHARES", "LAKH_SHARES", "CRORE_SHARES"
        }:
            raise ValueError("SHARES mapping has unknown share-count scale")
        allowed_dimensions = json.loads(dimensions_json or "[]")
        if period_type not in {"DURATION", "INSTANT"}:
            raise ValueError(f"{normalized_field}: mapping must declare DURATION or INSTANT context")
        expected_start = _period_date(period_start_expected)
        if period_type == "DURATION" and not expected_start:
            raise ValueError(f"{normalized_field}: duration mapping must declare its exact start date")
        facts = db.execute("""
            SELECT fact_index,qname,unit_measures_json,dimensions_json,period_start,period_end,
                   instant_date,numeric_value,raw_value,decimals,precision,scale,entity_identifier,
                   validation_status,source_sha256,taxonomy_version,is_duplicate
            FROM value_xbrl_fact_staging
            WHERE filing_id=? AND validation_status='ACCEPTED' AND is_duplicate=0
              AND qname=? AND taxonomy_version=? AND source_sha256=?
            ORDER BY COALESCE(period_start,''),fact_index
        """, (filing_id, qname, taxonomy_version, checksum)).fetchall()
        matches = []
        for fact in facts:
            (fact_index, fact_qname, units_json, fact_dimensions_json, period_start,
             period_end, instant_date, numeric_value, raw_value, decimals, precision,
             fact_scale, entity_id, fact_status, fact_checksum, fact_version, is_duplicate) = fact
            units = json.loads(units_json or "[]")
            dimensions = json.loads(fact_dimensions_json or "[]")
            actual_end = _period_date(instant_date if period_type == "INSTANT" else period_end)
            if (unit_measure in units and dimensions == allowed_dimensions and actual_end == end_date
                    and (period_type == "INSTANT" or _period_date(period_start) == expected_start)
                    and fact_status == "ACCEPTED" and fact_checksum == checksum
                    and fact_version == taxonomy_version and not is_duplicate):
                matches.append({
                    "fact_index": fact_index, "numeric_value": numeric_value,
                    "raw_value": raw_value, "unit_measures": units,
                    "dimensions": dimensions, "period_start": period_start,
                    "period_end": period_end, "instant_date": instant_date,
                    "decimals": decimals, "precision": precision,
                    "xbrl_scale": fact_scale, "entity_identifier": entity_id,
                })
        if not matches:
            missing.append(normalized_field)
            continue
        values = [item["numeric_value"] for item in matches]
        if any(value is None for value in values):
            raise ValueError(f"{normalized_field}: approved mapping resolved to a nonnumeric fact")
        derived[normalized_field] = _derive(derivation_rule, [float(value) for value in values])
        mapping_ids[normalized_field] = mapping_id
        source_facts[normalized_field] = [item["fact_index"] for item in matches]
        fact_values_for_audit[normalized_field] = matches
        units_by_field[normalized_field] = {unit_measure}

    money_scales = {row[0] for row in db.execute("""
        SELECT DISTINCT normalization_scale FROM value_xbrl_mapping_approvals
        WHERE taxonomy_version=? AND approval_status='APPROVED' AND statement_basis=?
          AND normalized_field<>'SHARES'
    """, (taxonomy_version, basis))}
    if len(money_scales) != 1:
        raise ValueError("Approved monetary mappings must declare one consistent scale")
    share_scales = {row[0] for row in db.execute("""
        SELECT DISTINCT normalization_scale FROM value_xbrl_mapping_approvals
        WHERE taxonomy_version=? AND approval_status='APPROVED' AND statement_basis=?
          AND normalized_field='SHARES'
    """, (taxonomy_version, basis))}
    if len(share_scales) != 1:
        raise ValueError("Approved share-count mapping must declare one explicit scale")
    row: dict[str, Any] = {
        "SYMBOL": symbol,
        "SECTOR": sector,
        "ISIN": isin or registry_isin,
        "PERIOD_END": end_date,
        "FILING_DATE": (filing_date or "")[:10],
        "SOURCE_URL": xbrl_url or source_url,
        "STATEMENT_BASIS": basis,
        "SOURCE_FILING_ID": filing_id,
        "SOURCE_SHA256": checksum,
        "SOURCE_MAPPING_IDS": json.dumps(mapping_ids, sort_keys=True),
        "SOURCE_FACTS": json.dumps(source_facts, sort_keys=True),
        "SOURCE_FACT_AUDIT": json.dumps(fact_values_for_audit, sort_keys=True),
        "FINANCIAL_CURRENCY": "INR",
        "FINANCIAL_SCALE": next(iter(money_scales)),
        "SHARES_UNIT": next(iter(share_scales)),
        "PRICE_CURRENCY": "INR",
        "VALIDATION_STATUS": "REVIEW",
        "MISSING_MAPPED_FIELDS": missing,
        **derived,
    }
    stage_normalized_filing_record(db, filing_id, row)
    return row


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filing-id", required=True)
    parser.add_argument("--sector", required=True, help="Verified sector label for this issuer")
    parser.add_argument("--isin")
    parser.add_argument("--database", type=Path,
                        default=PROJECT_ROOT / "nse_stock_prices.sqlite3")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=30) as connection:
        candidate = build_candidate_from_staged_filing(
            connection, args.filing_id, sector=args.sector, isin=args.isin
        )
        accepted, errors = validate_normalized_filing_candidate(connection, args.filing_id)
    print(f"Candidate staged for {candidate['SYMBOL']}; mapped fields: "
          f"{len(candidate['SOURCE_MAPPING_IDS'])}; missing mappings: "
          f"{', '.join(candidate['MISSING_MAPPED_FIELDS']) or 'none'}; "
          f"validation: {'ACCEPTED' if accepted else 'REJECTED'}")
    for error in errors:
        print(error)
