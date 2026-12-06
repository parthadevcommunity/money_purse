"""Download and preserve original NSE filing documents unchanged."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import urlparse
from urllib.parse import unquote

import requests

from .filing_store import ensure_schema, utc_now


from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
RAW_DIR = ROOT / "data" / "raw" / "nse_filings"
BSE_RAW_DIR = ROOT / "data" / "raw" / "bse_filings"
ALLOWED_HOSTS = {"nseindia.com", "www.nseindia.com", "nsearchives.nseindia.com",
                 "betanseapi.nseindia.com", "www.bseindia.com", "bseindia.com",
                 "api.bseindia.com"}


def _allowed(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname in ALLOWED_HOSTS


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stored_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        # Supports isolated temp directories in tests without changing production paths.
        return str(path)


def download_filing(db: sqlite3.Connection, filing_id: str, *, timeout: float = 45,
                    retries: int = 3, session: requests.Session | None = None) -> dict[str, str | int | None]:
    ensure_schema(db)
    row = db.execute(
        "SELECT symbol,COALESCE(NULLIF(xbrl_url,''),source_url),original_path,sha256,retry_count,source_url "
        "FROM value_filing_registry WHERE filing_id=?",
        (filing_id,),
    ).fetchone()
    if not row:
        raise KeyError(f"Unknown filing id: {filing_id}")
    symbol, url, original_path, saved_hash, retry_count, source_url = row
    if not url:
        message = "Filing row has no document download URL"
        db.execute("UPDATE value_filing_registry SET status='REJECTED',error_message=? WHERE filing_id=?",
                   (message, filing_id))
        return {"status": "REJECTED", "error": message, "sha256": None, "path": None}
    if not _allowed(url):
        message = "Download URL is outside the approved NSE/BSE source allowlist"
        db.execute("UPDATE value_filing_registry SET status='REJECTED',error_message=? WHERE filing_id=?",
                   (message, filing_id))
        return {"status": "REJECTED", "error": message, "sha256": None, "path": None}

    if original_path:
        existing = ROOT / original_path
        if existing.exists():
            actual = _sha256(existing)
            if not saved_hash or actual == saved_hash:
                return {"status": "DOWNLOADED", "error": None, "sha256": actual, "path": original_path}

    extension = Path(urlparse(url).path).suffix.lower()
    if not extension or len(extension) > 8:
        extension = ".xbrl" if "bseindia.com" not in url else ".pdf"
    safe_symbol = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in symbol)
    folder = (BSE_RAW_DIR if "bseindia.com" in url else RAW_DIR) / safe_symbol
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{filing_id[:24]}{extension}"
    if target.exists():
        target = folder / f"{filing_id[:24]}-{_sha256(target)[:12]}{extension}"
    partial = target.with_name(target.name + ".part")
    client = session or requests.Session()
    client.headers.update({"User-Agent": "Mozilla/5.0 (compatible; MoneyPurseValueFilingCollector/1.0)",
                           "Accept": "application/octet-stream, application/pdf, application/zip, application/xml, text/xml, */*",
                           "Referer": "https://www.bseindia.com/" if "bseindia.com" in url else "https://www.nseindia.com/"})
    last_error: Exception | None = None
    attempts = max(1, retries)
    # BSE moves older corporate filings from AttachLive to AttachHis; the same
    # attachment name is served from the archive path once the live link rots.
    url_candidates = [url]
    if "bseindia.com" in url and "/AttachLive/" in url:
        url_candidates.append(url.replace("/AttachLive/", "/AttachHis/"))
    candidate_index = 0

    for attempt in range(attempts):
        db.execute("UPDATE value_filing_registry SET retry_count=retry_count+1,error_message=NULL WHERE filing_id=?",
                   (filing_id,))
        db.commit()
        offset = partial.stat().st_size if partial.exists() else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        try:
            request_url = url_candidates[candidate_index]
            response = None
            for _redirect in range(6):
                response = client.get(request_url, timeout=timeout, stream=True, headers=headers,
                                      allow_redirects=False)
                if response.status_code not in {301, 302, 303, 307, 308}:
                    break
                location = getattr(response, "headers", {}).get("Location")
                if not location:
                    raise ValueError("NSE redirect omitted Location header")
                from urllib.parse import urljoin
                next_url = urljoin(request_url, location)
                if not _allowed(next_url):
                    raise ValueError("NSE redirected outside the approved HTTPS host allowlist")
                request_url = next_url
            else:
                raise ValueError("Too many NSE redirects")
            assert response is not None
            response.raise_for_status()
            response_headers = getattr(response, "headers", {}) or {}
            append = offset > 0 and response.status_code == 206
            if response.status_code == 206:
                content_range = response_headers.get("Content-Range", "")
                match = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range.strip(), re.I)
                expected_start = offset if append else 0
                if not match or int(match.group(1)) != expected_start:
                    raise ValueError("NSE returned an invalid Content-Range; partial file was not accepted")
            if offset and not append:
                # Server ignored Range; restart the temporary file, never the original.
                offset = 0
            with partial.open("ab" if append else "wb") as stream:
                for chunk in response.iter_content(chunk_size=1024 * 128):
                    if chunk:
                        stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            response.close()
            if partial.stat().st_size == 0:
                raise ValueError("NSE returned an empty filing document")
            response_length = response_headers.get("Content-Length")
            if response.status_code == 206 and match:
                expected_chunk = int(match.group(2)) - int(match.group(1)) + 1
                actual_chunk = partial.stat().st_size - (offset if append else 0)
                if expected_chunk != actual_chunk:
                    raise ValueError("Partial response byte count does not match Content-Range")
                if match.group(3) == "*":
                    raise ValueError("Partial response omitted the total file size")
            if response_length and int(response_length) != partial.stat().st_size - (offset if append else 0):
                raise ValueError("Downloaded byte count does not match Content-Length")
            total_length = None
            if response.status_code == 206 and match and match.group(3) != "*":
                total_length = int(match.group(3))
            elif response_length:
                total_length = int(response_length)
            if total_length is not None and partial.stat().st_size != total_length:
                raise ValueError("Downloaded byte count does not match the advertised total length")
            checksum = _sha256(partial)
            disposition = response_headers.get("Content-Disposition", "")
            filename_match = re.search(r"filename\*?=(?:UTF-8''|\")?([^\";]+)", disposition, re.I)
            original_filename = unquote(filename_match.group(1).strip()) if filename_match else Path(urlparse(request_url).path).name
            file_format = Path(original_filename).suffix.lower().lstrip(".") or extension.lstrip(".")
            metadata = (
                original_filename or None, file_format or None, partial.stat().st_size,
                response.status_code, response_headers.get("Content-Type"),
                int(response_length) if response_length and response_length.isdigit() else total_length,
                response_headers.get("ETag"), response_headers.get("Last-Modified"), request_url,
            )
            duplicate = db.execute(
                "SELECT filing_id,original_path FROM value_filing_registry WHERE sha256=? AND filing_id<>? LIMIT 1",
                (checksum, filing_id),
            ).fetchone()
            if duplicate:
                partial.unlink(missing_ok=True)
                db.execute("""
                    UPDATE value_filing_registry SET status='DOWNLOADED',sha256=?,
                        original_path=?,duplicate_of=?,downloaded_at=?,error_message=NULL,
                        original_filename=?,file_format=?,file_size=?,http_status=?,http_content_type=?,
                        http_content_length=?,http_etag=?,http_last_modified=?,http_final_url=? WHERE filing_id=?
                """, (checksum, duplicate[1], duplicate[0], utc_now(), *metadata, filing_id))
                db.commit()
                return {"status": "DOWNLOADED", "error": None, "sha256": checksum,
                        "path": duplicate[1], "duplicate_of": duplicate[0]}
            # The immutable original is moved only when the target doesn't exist.
            if target.exists():
                existing_checksum = _sha256(target)
                if existing_checksum == checksum:
                    partial.unlink(missing_ok=True)
                    relative = _stored_path(target)
                    db.execute("""
                        UPDATE value_filing_registry SET status='DOWNLOADED',original_path=?,sha256=?,
                            downloaded_at=?,error_message=NULL,original_filename=?,file_format=?,file_size=?,
                            http_status=?,http_content_type=?,http_content_length=?,http_etag=?,
                            http_last_modified=?,http_final_url=? WHERE filing_id=?
                    """, (relative, checksum, utc_now(), *metadata, filing_id))
                    db.commit()
                    return {"status": "DOWNLOADED", "error": None, "sha256": checksum, "path": relative}
                target = folder / f"{filing_id[:24]}-{checksum[:12]}{extension}"
            if target.exists():
                raise FileExistsError(f"Refusing to overwrite existing original: {target}")
            partial.replace(target)
            relative = _stored_path(target)
            db.execute("""
                UPDATE value_filing_registry SET status='DOWNLOADED',original_path=?,sha256=?,
                    downloaded_at=?,error_message=NULL,original_filename=?,file_format=?,file_size=?,
                    http_status=?,http_content_type=?,http_content_length=?,http_etag=?,
                    http_last_modified=?,http_final_url=? WHERE filing_id=?
            """, (relative, checksum, utc_now(), *metadata, filing_id))
            db.commit()
            return {"status": "DOWNLOADED", "error": None, "sha256": checksum, "path": relative}
        except (requests.RequestException, OSError, ValueError) as error:
            last_error = error
            status_code = getattr(getattr(error, "response", None), "status_code", None)
            if status_code == 404 and candidate_index + 1 < len(url_candidates):
                # Archive copy is a different document; restart the partial file.
                candidate_index += 1
                partial.unlink(missing_ok=True)
                continue
            if attempt + 1 < attempts:
                continue

    message = f"{type(last_error).__name__}: {last_error}" if last_error else "Download failed"
    db.execute("UPDATE value_filing_registry SET status='DISCOVERED',error_message=? WHERE filing_id=?",
               (message, filing_id))
    db.commit()
    return {"status": "DISCOVERED", "error": message,
            "sha256": None, "path": _stored_path(partial) if partial.exists() else None}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--filing-id", required=True)
    parser.add_argument("--database", type=Path, default=ROOT / "nse_stock_prices.sqlite3")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=30) as connection:
        result = download_filing(connection, args.filing_id)
    print(f"{result['status']}: {result.get('path') or result.get('error')}")
