"""Structural XBRL inspection only; no accounting concepts are mapped here."""

from __future__ import annotations

import io
import re
import sqlite3
import zipfile
from html.entities import html5
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from xml.etree import ElementTree as ET


XBRL_INSTANCE_NS = "http://www.xbrl.org/2003/instance"
LINK_NS = "http://www.xbrl.org/2003/linkbase"
XLINK_NS = "http://www.w3.org/1999/xlink"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
VERSION_PATTERN = re.compile(r"(?:^|[-_/])((?:19|20)\d{2})[-_.](\d{2})[-_.](\d{2})(?:\D|$)")
STANDARD_TAXONOMY_HINTS = ("ind-as", "indas", "in-gaap", "in-cas", "ifrs", "xbrl.org")


class XBRLInspectionError(ValueError):
    pass


def _tag_parts(tag: str) -> tuple[str | None, str]:
    if tag.startswith("{"):
        namespace, local = tag[1:].split("}", 1)
        return namespace, local
    return None, tag


def _lexical_qname(value: str | None, namespaces: dict[str, str]) -> tuple[str | None, str]:
    if not value:
        return None, ""
    if ":" not in value:
        return namespaces.get(""), value
    prefix, local = value.split(":", 1)
    return namespaces.get(prefix), local


def _extension(namespace: str | None) -> bool:
    if not namespace:
        return False
    lowered = namespace.lower()
    return not any(hint in lowered for hint in STANDARD_TAXONOMY_HINTS)


def _numeric_value(raw: str, sign: str | None, scale: str | None) -> float | None:
    text = raw.strip().replace(",", "")
    if not text:
        return None
    try:
        value = Decimal(text)
        if sign == "-":
            value = -value
        if scale not in (None, ""):
            value *= Decimal(10) ** int(scale)
        return float(value)
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _fraction_value(element: ET.Element, sign: str | None, scale: str | None) -> float | None:
    numerator = denominator = None
    for child in element.iter():
        _, local = _tag_parts(child.tag)
        if local == "numerator":
            numerator = _numeric_value("".join(child.itertext()), None, None)
        elif local == "denominator":
            denominator = _numeric_value("".join(child.itertext()), None, None)
    if numerator is None or denominator in (None, 0):
        return None
    return _numeric_value(str(numerator / denominator), sign, scale)


def _xml_safe_html_entities(payload: bytes) -> bytes:
    """Translate named HTML entities used by NSE iXBRL into XML references."""
    xml_entities = {b"amp", b"lt", b"gt", b"apos", b"quot"}

    def replace(match: re.Match[bytes]) -> bytes:
        name = match.group(1)
        if name in xml_entities:
            return match.group(0)
        character = html5.get(name.decode("ascii", "ignore") + ";")
        if not character:
            return match.group(0)
        return "".join(f"&#x{ord(char):X};" for char in character).encode("ascii")

    return re.sub(rb"&([A-Za-z][A-Za-z0-9]+);", replace, payload)


def _read_container(data: bytes, filename: str) -> tuple[bytes, str]:
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            candidates = [name for name in archive.namelist()
                          if name.lower().endswith((".xml", ".xhtml", ".html"))
                          and not name.lower().endswith((".xsd", ".xml.xsd"))]
            if not candidates:
                raise XBRLInspectionError("Archive contains no XML/XHTML instance document")
            # Prefer a file named like an instance; taxonomy/linkbase XML is not an instance.
            preferred = [name for name in candidates if any(token in name.lower() for token in ("instance", "filing", "report"))]
            selected = sorted(preferred or candidates)[0]
            return archive.read(selected), selected
    return data, filename


def inspect_xbrl(data: bytes, filename: str = "filing.xml") -> dict[str, Any]:
    """Extract XBRL structure, contexts, units and facts without taxonomy mapping."""
    payload, document_name = _read_container(data, filename)
    payload = _xml_safe_html_entities(payload)
    namespace_map: dict[str, str] = {}
    try:
        for _, (prefix, uri) in ET.iterparse(io.BytesIO(payload), events=("start-ns",)):
            namespace_map[prefix or ""] = uri
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise XBRLInspectionError(f"Malformed XML/XBRL: {error}") from error

    schema_refs: list[str] = []
    for element in root.iter():
        namespace, local = _tag_parts(element.tag)
        if namespace == LINK_NS and local == "schemaRef":
            href = element.attrib.get(f"{{{XLINK_NS}}}href") or element.attrib.get("href")
            if href:
                schema_refs.append(unquote(href.strip()))
    schema_refs = list(dict.fromkeys(schema_refs))
    taxonomy_versions: list[str] = []
    for ref in schema_refs:
        match = VERSION_PATTERN.search(ref)
        if match:
            taxonomy_versions.append("-".join(match.groups()))
    taxonomy_versions = list(dict.fromkeys(taxonomy_versions))

    contexts: dict[str, dict[str, Any]] = {}
    units: dict[str, dict[str, Any]] = {}
    for element in root.iter():
        _, local = _tag_parts(element.tag)
        if local == "context" and element.attrib.get("id"):
            context_id = element.attrib["id"]
            details: dict[str, Any] = {"id": context_id, "identifier": None,
                                       "entity_identifier": None,
                                       "start_date": None, "end_date": None,
                                       "instant": None, "dimensions": []}
            for node in element.iter():
                _, child_local = _tag_parts(node.tag)
                if child_local == "identifier":
                    details["identifier"] = {"scheme": node.attrib.get("scheme"), "value": (node.text or "").strip()}
                    details["entity_identifier"] = (node.text or "").strip()
                elif child_local in {"startDate", "endDate", "instant"}:
                    details[{"startDate": "start_date", "endDate": "end_date", "instant": "instant"}[child_local]] = (node.text or "").strip()
                elif child_local in {"explicitMember", "typedMember"}:
                    dimension_ns, dimension = _lexical_qname(node.attrib.get("dimension"), namespace_map)
                    member_ns, member = _lexical_qname((node.text or "").strip(), namespace_map)
                    typed_value = None
                    if child_local == "typedMember":
                        typed_value = "".join(node.itertext()).strip()
                    details["dimensions"].append({"kind": child_local, "dimension": dimension,
                                                   "dimension_namespace": dimension_ns,
                                                   "member": member, "member_namespace": member_ns,
                                                   "typed_value": typed_value})
            contexts[context_id] = details
        elif local == "unit" and element.attrib.get("id"):
            measures = []
            for node in element.iter():
                _, measure_local = _tag_parts(node.tag)
                if measure_local == "measure":
                    measures.append((node.text or "").strip())
            units[element.attrib["id"]] = {
                "id": element.attrib["id"], "measures": measures,
                "numerator": measures[:1], "denominator": measures[1:],
            }

    facts: list[dict[str, Any]] = []
    seen_concepts: set[str] = set()
    extension_concepts: set[str] = set()
    fact_signatures: dict[tuple[str, str | None, str | None], int] = {}
    for element in root.iter():
        namespace, local = _tag_parts(element.tag)
        attrs = element.attrib
        inline_name = attrs.get("name") if local in {"nonFraction", "fraction", "nonNumeric"} else None
        context_id = attrs.get("contextRef")
        if not context_id and not inline_name:
            continue
        if inline_name:
            namespace, concept = _lexical_qname(inline_name, namespace_map)
        else:
            concept = local
        # Exclude structural XBRL elements from fact staging.
        if local in {"context", "unit", "schemaRef", "explicitMember", "typedMember"}:
            continue
        raw_value = "".join(element.itertext()).strip()
        is_nil = attrs.get(f"{{{XSI_NS}}}nil", "false").lower() == "true"
        if is_nil:
            raw_value = ""
        context = contexts.get(context_id or "", {})
        unit_id = attrs.get("unitRef")
        scale = attrs.get("scale")
        sign = attrs.get("sign")
        if local == "fraction":
            numeric = _fraction_value(element, sign, scale)
        else:
            numeric = _numeric_value(raw_value, sign, scale) if (unit_id or local == "nonFraction") else None
        qname = f"{{{namespace}}}{concept}" if namespace else concept
        seen_concepts.add(qname)
        is_extension = _extension(namespace)
        if is_extension:
            extension_concepts.add(qname)
        facts.append({
            "namespace": namespace, "concept": concept, "qname": qname,
            "context_id": context_id,
            "entity_identifier": context.get("entity_identifier"),
            "period_start": context.get("start_date"), "period_end": context.get("end_date"),
            "instant_date": context.get("instant"), "unit_id": unit_id,
            "unit_measures": units.get(unit_id, {}).get("measures", []),
            "raw_value": raw_value, "numeric_value": numeric,
            "dimensions": context.get("dimensions", []),
            "decimals": attrs.get("decimals"), "precision": attrs.get("precision"), "scale": scale,
            "is_extension": is_extension,
        })
        signature = (qname, context_id, unit_id)
        if signature in fact_signatures:
            facts[-1]["is_duplicate"] = True
            facts[-1]["duplicate_of"] = fact_signatures[signature]
        else:
            fact_signatures[signature] = len(facts) - 1
            facts[-1]["is_duplicate"] = False

    if not schema_refs and not facts and not contexts:
        raise XBRLInspectionError("Document has no XBRL schema references, contexts or facts")
    return {
        "document_name": document_name,
        "namespaces": namespace_map,
        "schema_refs": schema_refs,
        "taxonomy_versions": taxonomy_versions,
        "contexts": list(contexts.values()),
        "units": list(units.values()),
        "concepts": sorted(seen_concepts),
        "extension_concepts": sorted(extension_concepts),
        "extension_classification": "namespace heuristic; requires taxonomy resolution",
        "facts": facts,
        "duplicate_fact_count": sum(bool(fact.get("is_duplicate")) for fact in facts),
    }


def inspect_path(path: Path) -> dict[str, Any]:
    return inspect_xbrl(path.read_bytes(), path.name)


def inspect_registered_filing(db: sqlite3.Connection, filing_id: str) -> dict[str, Any]:
    """Inspect one downloaded original and persist raw facts only to staging."""
    from .filing_store import ensure_schema, persist_inspection, utc_now
    from .taxonomy_registry import register_reference

    ensure_schema(db)
    row = db.execute(
        "SELECT original_path,source_url,status FROM value_filing_registry WHERE filing_id=?",
        (filing_id,),
    ).fetchone()
    if not row:
        raise KeyError(f"Unknown filing id: {filing_id}")
    relative_path, source_url, current_status = row
    if current_status != "DOWNLOADED" or not relative_path:
        raise XBRLInspectionError(f"Filing is not downloaded (status={current_status})")
    from market_analytics import PROJECT_ROOT
    path = PROJECT_ROOT / relative_path
    try:
        result = inspect_path(path)
        for ref in result["schema_refs"]:
            register_reference(db, ref, source_url)
        status = persist_inspection(db, filing_id, result)
        db.commit()
        result["filing_status"] = status
        return result
    except XBRLInspectionError as error:
        db.execute("""
            UPDATE value_filing_registry SET status='REJECTED',inspected_at=?,
                taxonomy_status='UNKNOWN',error_message=? WHERE filing_id=?
        """, (utc_now(), str(error), filing_id))
        db.commit()
        raise


if __name__ == "__main__":
    import argparse
    import sqlite3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filing-id", required=True)
    from market_analytics import PROJECT_ROOT
    parser.add_argument("--database", type=Path, default=PROJECT_ROOT / "nse_stock_prices.sqlite3")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=30) as connection:
        inspection = inspect_registered_filing(connection, args.filing_id)
    print(f"Status: {inspection['filing_status']}; schemas: {len(inspection['schema_refs'])}; contexts: {len(inspection['contexts'])}; units: {len(inspection['units'])}; facts: {len(inspection['facts'])}; extensions: {len(inspection['extension_concepts'])}")
