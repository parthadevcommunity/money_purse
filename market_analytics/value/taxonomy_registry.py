"""Versioned cache for taxonomies explicitly referenced by an XBRL filing."""

from __future__ import annotations

import hashlib
import io
import re
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse
from xml.etree import ElementTree as ET

import requests

from .filing_store import ensure_schema, utc_now


from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
TAXONOMY_DIR = ROOT / "data" / "taxonomy"
ALLOWED_HOSTS = {"nseindia.com", "www.nseindia.com", "nsearchives.nseindia.com",
                 "xbrl.org", "www.xbrl.org", "www.mca.gov.in", "mca.gov.in"}
VERSION_PATTERN = re.compile(r"(?:^|[-_/])((?:19|20)\d{2})[-_.](\d{2})[-_.](\d{2})(?:\D|$)")
XSD_NS = "http://www.w3.org/2001/XMLSchema"
XLINK_NS = "http://www.w3.org/1999/xlink"


def version_from_ref(ref: str) -> str | None:
    match = VERSION_PATTERN.search(ref)
    return "-".join(match.groups()) if match else None


def _allowed(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and any(
        parsed.hostname == host or (parsed.hostname and parsed.hostname.endswith("." + host))
        for host in ALLOWED_HOSTS
    )


def referenced_resources(data: bytes, base_url: str) -> list[str]:
    """Collect schema imports/includes and linkbase/role references from a cached taxonomy file."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    refs: list[str] = []
    for element in root.iter():
        _, local = _parts(element.tag)
        for attribute in ("schemaLocation", f"{{{XLINK_NS}}}href", "href"):
            target = element.attrib.get(attribute)
            if target:
                target = target.strip()
                if target.startswith("#"):
                    continue
                refs.append(urldefrag(urljoin(base_url, target))[0])
        if local == "import" and element.attrib.get("namespace"):
            # Namespace is metadata, not a retrievable URL by itself.
            continue
    return list(dict.fromkeys(refs))


def _parts(tag: str) -> tuple[str | None, str]:
    if tag.startswith("{"):
        return tuple(tag[1:].split("}", 1))  # type: ignore[return-value]
    return None, tag


def _inspect_xsd(data: bytes) -> tuple[str | None, list[str]]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None, []
    namespace, local = _parts(root.tag)
    if namespace != XSD_NS or local != "schema":
        return None, []
    return root.attrib.get("targetNamespace"), []


def _stored_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def register_reference(db: sqlite3.Connection, schema_ref: str,
                       source_url: str | None = None) -> None:
    ensure_schema(db)
    resolved = urljoin(source_url or "", schema_ref)
    db.execute("""
        INSERT INTO value_taxonomy_registry(schema_ref,taxonomy_version,source_url,status,last_checked_at)
        VALUES(?,?,?,'DISCOVERED',?)
        ON CONFLICT(schema_ref) DO UPDATE SET
            taxonomy_version=COALESCE(value_taxonomy_registry.taxonomy_version,excluded.taxonomy_version),
            source_url=COALESCE(value_taxonomy_registry.source_url,excluded.source_url)
    """, (resolved, version_from_ref(resolved), resolved, utc_now()))


def cache_taxonomy(db: sqlite3.Connection, schema_ref: str, timeout: float = 30,
                   base_url: str | None = None,
                   session: requests.Session | None = None) -> dict[str, str | None]:
    """Fetch a referenced schema without overwriting prior bytes; reject untrusted hosts."""
    schema_ref = urljoin(base_url or "", schema_ref)
    register_reference(db, schema_ref)
    parsed = urlparse(schema_ref)
    if not _allowed(schema_ref):
        error = "Taxonomy host is outside the approved source allowlist"
        db.execute("UPDATE value_taxonomy_registry SET status='REJECTED',error_message=?,last_checked_at=? WHERE schema_ref=?",
                   (error, utc_now(), schema_ref))
        return {"status": "REJECTED", "error": error, "cache_path": None, "sha256": None}

    cached = db.execute(
        "SELECT taxonomy_version,cache_path,sha256,status FROM value_taxonomy_registry WHERE schema_ref=?",
        (schema_ref,),
    ).fetchone()
    if cached and cached[3] == "RESOLVED" and cached[1] and cached[2]:
        cached_path = Path(cached[1])
        if not cached_path.is_absolute():
            cached_path = ROOT / cached_path
        expected_version = version_from_ref(schema_ref)
        version_matches = expected_version is None or cached[0] == expected_version
        if cached_path.is_file() and version_matches and hashlib.sha256(cached_path.read_bytes()).hexdigest() == cached[2]:
            return {"status": "RESOLVED", "error": None, "cache_path": str(cached_path),
                    "sha256": cached[2], "namespace": None, "cached": "verified"}

    try:
        client = session or requests.Session()
        response = client.get(schema_ref, timeout=timeout, headers={"User-Agent": "MoneyPurseValueFilingInspector/1.0"})
        response.raise_for_status()
        content = response.content
        if zipfile.is_zipfile(io.BytesIO(content)):
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                xsd_names = [name for name in archive.namelist() if name.lower().endswith(".xsd")]
                if not xsd_names:
                    raise ValueError("Taxonomy archive contains no XSD files")
                # Preserve the original archive unchanged; registry namespace may be multi-file.
                target_namespace = None
                for name in sorted(xsd_names):
                    candidate, _ = _inspect_xsd(archive.read(name))
                    target_namespace = target_namespace or candidate
        else:
            target_namespace, _ = _inspect_xsd(content)
            if target_namespace is None:
                try:
                    root = ET.fromstring(content)
                except ET.ParseError as error:
                    raise ValueError("Referenced resource is not valid XML") from error
                namespace, local = _parts(root.tag)
                is_schema = namespace == XSD_NS and local == "schema"
                is_linkbase = namespace == "http://www.xbrl.org/2003/linkbase" and local == "linkbase"
                if not (is_schema or is_linkbase):
                    raise ValueError("Referenced resource is neither XML Schema nor XBRL linkbase")
        checksum = hashlib.sha256(content).hexdigest()
        base = Path(unquote_path(parsed.path)).name or "taxonomy.xsd"
        directory = TAXONOMY_DIR / hashlib.sha256(schema_ref.encode("utf-8")).hexdigest()[:16]
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / base
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != checksum:
            target = directory / f"{checksum[:12]}-{base}"
        if not target.exists():
            target.write_bytes(content)
        db.execute("""
            UPDATE value_taxonomy_registry SET namespace=?,cache_path=?,sha256=?,status='RESOLVED',
                last_checked_at=?,error_message=NULL WHERE schema_ref=?
        """, (target_namespace, _stored_path(target), checksum, utc_now(), schema_ref))
        return {"status": "RESOLVED", "error": None,
                "cache_path": _stored_path(target), "sha256": checksum,
                "namespace": target_namespace}
    except (requests.RequestException, OSError, ValueError, zipfile.BadZipFile) as error:
        message = f"{type(error).__name__}: {error}"
        db.execute("UPDATE value_taxonomy_registry SET status='MISSING',error_message=?,last_checked_at=? WHERE schema_ref=?",
                   (message, utc_now(), schema_ref))
        return {"status": "MISSING", "error": message, "cache_path": None, "sha256": None}


def resolve_taxonomy_tree(db: sqlite3.Connection, schema_refs: list[str], *, timeout: float = 30,
                          session: requests.Session | None = None, max_resources: int = 100) -> dict[str, int]:
    """Resolve explicitly referenced schemas and their declared schema/linkbase dependencies.

    Traversal is bounded and every URL must pass the same HTTPS host allowlist. No
    namespace is inferred into a resource URL.
    """
    client = session or requests.Session()
    queue = list(dict.fromkeys(schema_refs))
    seen: set[str] = set()
    graph: dict[str, list[str]] = {}
    resolved = missing = rejected = 0
    while queue and len(seen) < max_resources:
        ref = queue.pop(0)
        if ref in seen:
            continue
        seen.add(ref)
        result = cache_taxonomy(db, ref, timeout=timeout, session=client)
        if result["status"] == "RESOLVED":
            resolved += 1
            path = Path(str(result["cache_path"]))
            if not path.is_absolute():
                path = ROOT / path
            content = path.read_bytes()
            dependencies: list[str] = []
            if zipfile.is_zipfile(io.BytesIO(content)):
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    for name in archive.namelist():
                        if name.lower().endswith((".xsd", ".xml")):
                            dependencies.extend(referenced_resources(archive.read(name), urljoin(ref, name)))
            else:
                dependencies.extend(referenced_resources(content, ref))
            graph[ref] = list(dict.fromkeys(dependencies))
            queue.extend(graph[ref])
        elif result["status"] == "REJECTED":
            rejected += 1
        else:
            missing += 1
    for ref in queue:
        if ref not in seen:
            register_reference(db, ref)
            db.execute("UPDATE value_taxonomy_registry SET status='MISSING',error_message=?,last_checked_at=? WHERE schema_ref=?",
                       ("Taxonomy dependency traversal limit reached", utc_now(), ref))
            missing += 1
    active: set[str] = set()
    complete: set[str] = set()
    cycles: set[tuple[str, str]] = set()

    def visit(node: str) -> None:
        if node in complete:
            return
        active.add(node)
        for child in graph.get(node, []):
            if child in active:
                cycles.add((node, child))
            elif child in graph:
                visit(child)
        active.remove(node)
        complete.add(node)

    for node in graph:
        visit(node)
    incomplete = bool(missing or rejected or cycles)
    if incomplete:
        for root in schema_refs:
            root = urljoin("", root)
            if root in seen:
                db.execute(
                    "UPDATE value_taxonomy_registry SET status='MISSING',error_message=? WHERE schema_ref=?",
                    (f"Taxonomy dependency resolution incomplete (missing={missing}, rejected={rejected}, cycles={len(cycles)})", root),
                )
    db.commit()
    return {"checked": len(seen), "resolved": resolved, "missing": missing,
            "rejected": rejected, "cycles": len(cycles)}


def unquote_path(path: str) -> str:
    from urllib.parse import unquote
    return unquote(path)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "nse_stock_prices.sqlite3")
    parser.add_argument("--retry-missing", action="store_true")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=30) as connection:
        ensure_schema(connection)
        states = ("DISCOVERED", "MISSING") if args.retry_missing else ("DISCOVERED",)
        placeholders = ",".join("?" for _ in states)
        refs = connection.execute(
            f"SELECT schema_ref FROM value_taxonomy_registry WHERE status IN ({placeholders})",
            states,
        ).fetchall()
        result = resolve_taxonomy_tree(connection, [row[0] for row in refs])
    print(f"Taxonomy resources checked: {result['checked']}; resolved: {result['resolved']}; missing: {result['missing']}; rejected: {result['rejected']}; cycles: {result['cycles']}")
