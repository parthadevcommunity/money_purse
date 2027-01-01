"""RAG for earnings-call transcripts: Nifty 500 list, chunks, vectors, search.

SQLite stays the source of truth. ChromaDB holds a rebuildable vector index
under ``data/rag/chroma``. Embeddings come from local Ollama
(``OLLAMA_EMBED_MODEL``, default ``nomic-embed-text``). No API key is needed.

Tables added:
- ``index_constituents``: dated index memberships (Nifty 500).
- ``concall_chunks``: transcript chunks with metadata and vectors.
- ``concall_chunk_fts``: FTS5 keyword index over chunks.
- ``concall_embedding_runs``: build/embed audit runs.
- ``concall_rag_queries``: asked questions, hits, and answers.

Commands:
    python3 -m market_analytics.tools.concall_rag nifty500 --apply
    python3 -m market_analytics.tools.concall_rag build --apply
    python3 -m market_analytics.tools.concall_rag status
    python3 -m market_analytics.tools.concall_rag search "TCS data centre demand" --symbol TCS
    python3 -m market_analytics.tools.concall_rag ask "What did TCS say about demand?" --symbol TCS

Full Nifty 500 concall loading is intentionally not part of this module yet.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
CHROMA_DIR = ROOT / "data" / "rag" / "chroma"
COLLECTION_NAME = "concall_chunks"
NIFTY500_URL = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
NIFTY500_RAW_DIR = ROOT / "data" / "raw" / "nifty500"
NIFTY500_INDEX = "NIFTY 500"

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_EMBED_MODEL = os.environ.get("OLLAMA_EMBED_MODEL", "nomic-embed-text")
DEFAULT_CHAT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
IST = ZoneInfo("Asia/Kolkata")

CHUNK_VERSION = "v1"
MAX_CHUNK_CHARS = 3000
OVERLAP_CHARS = 300
EXCERPT_CHARS = 1400
RETRY_TOP_K = 12
EMBED_BATCH_SIZE = 16
RRF_K = 60

STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "what", "did", "does", "was",
    "were", "are", "is", "about", "from", "have", "has", "had", "they", "them",
    "their", "there", "say", "said", "tell", "told", "any", "can", "could", "will",
    "would", "should", "how", "why", "when", "where", "which", "who", "you", "your",
    "company", "management", "concall", "call", "quarter", "quarterly", "earnings",
    "in", "on", "at", "to", "of", "a", "an", "or", "be", "by", "as", "it", "its",
}

# Common names used in questions. Direct ticker matches also work.
SYMBOL_ALIASES = {
    "tcs": "TCS", "tata consultancy": "TCS", "tata consultancy services": "TCS",
    "infosys": "INFY",
    "reliance": "RELIANCE", "reliance industries": "RELIANCE", "ril": "RELIANCE",
    "hdfc bank": "HDFCBANK", "hdfcbank": "HDFCBANK",
    "icici bank": "ICICIBANK", "icicibank": "ICICIBANK",
    "sbi": "SBIN", "state bank": "SBIN", "state bank of india": "SBIN",
    "axis bank": "AXISBANK", "axisbank": "AXISBANK",
    "kotak": "KOTAKBANK", "kotak bank": "KOTAKBANK",
    "kotak mahindra": "KOTAKBANK", "kotak mahindra bank": "KOTAKBANK",
    "bharti airtel": "BHARTIARTL", "airtel": "BHARTIARTL", "bharti": "BHARTIARTL",
    "itc": "ITC",
    "l&t": "LT", "larsen": "LT", "larsen & toubro": "LT",
    "larsen and toubro": "LT",
    "maruti": "MARUTI", "maruti suzuki": "MARUTI",
    "sun pharma": "SUNPHARMA", "sunpharma": "SUNPHARMA",
}

ASK_SYSTEM = (
    "You answer a question about Indian company earnings-call transcripts using ONLY "
    "the provided excerpts. Each excerpt starts with a tag such as [C123] and gives "
    "symbol, quarter, speaker and section.\n"
    "Read all excerpts first. If any excerpt directly answers the question, use it. "
    "A word match alone is not an answer. For example, a list that only mentions "
    "'opportunities in pricing' does not answer a question about pricing pressure. "
    "If the excerpts do not contain a direct answer, set found=false and answer exactly "
    "'Not found in the concall excerpts.' Do not guess or infer.\n"
    "answer: 1 to 5 simple sentences that state what management said. Name the company "
    "or companies when the answer covers more than one.\n"
    "sources: up to 5 items that support the answer. source is the tag without brackets "
    "(for example 'C123'). Use the tag of the excerpt that contains the quote. "
    "quote is 8 to 30 words copied exactly from that excerpt, including odd characters "
    "and spelling; do not correct spelling. No ellipsis.\n"
    "Return JSON only."
)
ASK_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "answer": {"type": "string"},
        "sources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["source", "quote"],
            },
        },
    },
    "required": ["found", "answer", "sources"],
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


_LIGATURE_TRANSLATION = str.maketrans({
    "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬀ": "ff",
    "Ư": "ff", "ư": "ff",
})


def _normalize(text: str) -> str:
    raw = (text or "").lower().translate(_LIGATURE_TRANSLATION)
    return " ".join(re.sub(r"[^a-z0-9%.\- ]+", " ", raw).split())


def _quote_found(quote: str, source: str) -> bool:
    q = _normalize(quote)
    if len(q) < 8:
        return False
    return q in _normalize(source)


def _question_terms(question: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", (question or "").lower())
    out: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if len(token) < 2 or token in STOP_WORDS or token in seen:
            continue
        seen.add(token)
        out.append(token)
    return out


def _excerpt_for_question(text: str, question: str,
                          limit: int = EXCERPT_CHARS) -> str:
    """Pick a snippet around the query terms instead of only the start."""
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    terms = _question_terms(question)
    if not terms:
        return clean[:limit]
    low = clean.lower()
    best_start = 0
    best_score = -1
    for term in terms:
        pos = low.find(term)
        while pos >= 0:
            start = max(0, min(pos - 350, len(clean) - limit))
            window = low[start:start + limit]
            score = sum(window.count(word) for word in terms)
            if score > best_score:
                best_score = score
                best_start = start
            pos = low.find(term, pos + len(term))
    return clean[best_start:best_start + limit]


def _retrieval_terms(question: str, symbols: list[str] | None = None) -> list[str]:
    ignored = set(SYMBOL_ALIASES)
    for alias in SYMBOL_ALIASES:
        ignored.update(alias.split())
    for symbol in symbols or []:
        ignored.add(str(symbol).lower())
    return [term for term in _question_terms(question) if term not in ignored]


def _should_retry(question: str, hits: list[dict[str, Any]]) -> bool:
    """Retry wider only when retrieved chunks mention all query topics."""
    if not hits:
        return False
    ignored = set(SYMBOL_ALIASES)
    for alias in SYMBOL_ALIASES:
        ignored.update(alias.split())
    for hit in hits:
        symbol = str(hit.get("symbol") or "").lower()
        if symbol:
            ignored.add(symbol)
    terms = [
        term for term in _question_terms(question)
        if term not in ignored
    ]
    if not terms:
        return False
    combined = " ".join((hit.get("text") or "").lower() for hit in hits)
    return all(term in combined for term in terms)


def _http_headers() -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
        ),
        "Accept": "text/csv,application/json,*/*",
        "Referer": "https://www.nseindia.com/",
    }


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS index_constituents (
            index_name TEXT NOT NULL,
            snapshot_date TEXT NOT NULL,
            symbol TEXT NOT NULL,
            company_name TEXT,
            industry TEXT,
            series TEXT,
            isin TEXT,
            source TEXT NOT NULL,
            source_url TEXT,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (index_name, snapshot_date, symbol)
        );

        CREATE TABLE IF NOT EXISTS concall_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            concall_id INTEGER NOT NULL,
            chunk_index INTEGER NOT NULL,
            source_kind TEXT NOT NULL,
            segment_seq_start INTEGER,
            segment_seq_end INTEGER,
            symbol TEXT NOT NULL,
            quarter_end TEXT NOT NULL,
            fy TEXT,
            quarter TEXT,
            sector TEXT,
            section TEXT,
            speaker TEXT,
            speakers TEXT,
            role TEXT,
            text TEXT NOT NULL,
            text_chars INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            chunk_version TEXT NOT NULL,
            embedding BLOB,
            embedding_model TEXT,
            embedding_dim INTEGER,
            embedded_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(concall_id, chunk_index)
        );

        CREATE INDEX IF NOT EXISTS idx_concall_chunks_call
            ON concall_chunks(concall_id, chunk_index);
        CREATE INDEX IF NOT EXISTS idx_concall_chunks_symbol
            ON concall_chunks(symbol, quarter_end);
        CREATE INDEX IF NOT EXISTS idx_concall_chunks_sector
            ON concall_chunks(sector);
        CREATE INDEX IF NOT EXISTS idx_concall_chunks_hash
            ON concall_chunks(content_hash);

        CREATE VIRTUAL TABLE IF NOT EXISTS concall_chunk_fts USING fts5(
            chunk_id UNINDEXED,
            concall_id UNINDEXED,
            text,
            symbol,
            quarter_end,
            sector
        );

        CREATE TABLE IF NOT EXISTS concall_embedding_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            model TEXT NOT NULL,
            chunk_version TEXT NOT NULL,
            calls INTEGER DEFAULT 0,
            chunks_new INTEGER DEFAULT 0,
            chunks_removed INTEGER DEFAULT 0,
            chunks_embedded INTEGER DEFAULT 0,
            chunks_skipped INTEGER DEFAULT 0,
            status TEXT NOT NULL,
            error TEXT
        );

        CREATE TABLE IF NOT EXISTS concall_rag_queries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asked_at TEXT NOT NULL,
            question TEXT NOT NULL,
            filters_json TEXT,
            mode TEXT NOT NULL,
            embed_model TEXT,
            model TEXT,
            found INTEGER NOT NULL,
            answer TEXT,
            sources_json TEXT,
            hits_json TEXT,
            elapsed_ms INTEGER
        );

        CREATE TABLE IF NOT EXISTS concall_rag_summary (
            symbol TEXT NOT NULL,
            quarter_end TEXT NOT NULL,
            summary TEXT NOT NULL,
            points_json TEXT NOT NULL DEFAULT '[]',
            model TEXT NOT NULL,
            chunk_count INTEGER NOT NULL,
            generated_at TEXT NOT NULL,
            PRIMARY KEY (symbol, quarter_end)
        );
        """
    )
    db.commit()


# ---------------------------------------------------------------------------
# Nifty 500 constituents
# ---------------------------------------------------------------------------


def fetch_nifty500(database: Path | str = DEFAULT_DATABASE, *, apply: bool = False,
                   url: str = NIFTY500_URL) -> dict[str, Any]:
    """Fetch the official Nifty 500 CSV. Dry run unless apply=True."""
    response = requests.get(url, headers=_http_headers(), timeout=60)
    response.raise_for_status()
    content = response.content
    text = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    rows: list[dict[str, Any]] = []
    fetched_at = _now_utc()
    snapshot_date = datetime.now(IST).date().isoformat()
    for raw in reader:
        symbol = (raw.get("Symbol") or "").strip().upper()
        if not symbol:
            continue
        rows.append({
            "symbol": symbol,
            "company_name": (raw.get("Company Name") or "").strip() or None,
            "industry": (raw.get("Industry") or "").strip() or None,
            "series": (raw.get("Series") or "").strip() or None,
            "isin": (raw.get("ISIN Code") or "").strip() or None,
        })
    result: dict[str, Any] = {
        "index_name": NIFTY500_INDEX,
        "snapshot_date": snapshot_date,
        "fetched_at": fetched_at,
        "source_url": url,
        "rows": len(rows),
        "raw_path": None,
        "applied": False,
        "sample": rows[:3],
    }
    if not apply:
        return result

    NIFTY500_RAW_DIR.mkdir(parents=True, exist_ok=True)
    base = NIFTY500_RAW_DIR / f"{snapshot_date}_ind_nifty500list.csv"
    raw_path = base
    if base.exists() and base.read_bytes() != content:
        raw_path = NIFTY500_RAW_DIR / (
            f"{snapshot_date}_{datetime.now(IST).strftime('%H%M%S')}_ind_nifty500list.csv"
        )
    if not raw_path.exists():
        raw_path.write_bytes(content)
    result["raw_path"] = str(raw_path.relative_to(ROOT))

    db = sqlite3.connect(str(database), timeout=60)
    try:
        ensure_schema(db)
        db.executemany(
            """INSERT INTO index_constituents
               (index_name, snapshot_date, symbol, company_name, industry, series,
                isin, source, source_url, fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(index_name, snapshot_date, symbol) DO UPDATE SET
                 company_name=excluded.company_name,
                 industry=excluded.industry,
                 series=excluded.series,
                 isin=excluded.isin,
                 source=excluded.source,
                 source_url=excluded.source_url,
                 fetched_at=excluded.fetched_at""",
            [
                (NIFTY500_INDEX, snapshot_date, r["symbol"], r["company_name"],
                 r["industry"], r["series"], r["isin"], "NSE", url, fetched_at)
                for r in rows
            ],
        )
        db.commit()
        result["applied"] = True
    finally:
        db.close()
    return result


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------


def _split_long_text(text: str, max_chars: int = MAX_CHUNK_CHARS,
                     overlap: int = OVERLAP_CHARS) -> list[str]:
    text = (text or "").strip()
    if len(text) <= max_chars:
        return [text] if text else []
    pieces: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + max_chars)
        if end < length:
            window = text[start:end]
            cut = max(window.rfind(". "), window.rfind("\n"), window.rfind(" "))
            if cut > max_chars * 0.5:
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            pieces.append(piece)
        if end >= length:
            break
        start = max(0, end - overlap)
    return pieces


def _make_chunk(concall: dict[str, Any], chunk_index: int, *, source_kind: str,
                text: str, section: str | None, speaker: str | None,
                speakers: str | None, role: str | None,
                seq_start: int | None, seq_end: int | None,
                sector: str | None) -> dict[str, Any]:
    body = (text or "").strip()
    return {
        "concall_id": int(concall["id"]),
        "chunk_index": chunk_index,
        "source_kind": source_kind,
        "segment_seq_start": seq_start,
        "segment_seq_end": seq_end,
        "symbol": str(concall["symbol"]).upper(),
        "quarter_end": concall["quarter_end"],
        "fy": concall.get("fy"),
        "quarter": concall.get("quarter"),
        "sector": sector or concall.get("sector") or "",
        "section": section or "",
        "speaker": speaker or "",
        "speakers": speakers or speaker or "",
        "role": role or "",
        "text": body,
        "text_chars": len(body),
        "content_hash": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "chunk_version": CHUNK_VERSION,
    }


def chunk_concall(concall: dict[str, Any], segments: list[sqlite3.Row],
                  sector: str | None = None) -> list[dict[str, Any]]:
    """Turn one concall into ~800-token chunks with speaker metadata."""
    chunks: list[dict[str, Any]] = []
    if segments:
        current: list[dict[str, Any]] = []
        current_len = 0

        def flush() -> None:
            nonlocal current, current_len
            if not current:
                return
            lines = [item["line"] for item in current]
            names = list(dict.fromkeys(item["speaker"] for item in current if item["speaker"]))
            roles = list(dict.fromkeys(item["role"] for item in current if item["role"]))
            chunk = _make_chunk(
                concall, len(chunks), source_kind="segment",
                text="\n\n".join(lines),
                section=current[0]["section"],
                speaker=names[0] if len(names) == 1 else ("Multiple" if names else ""),
                speakers=", ".join(names),
                role=roles[0] if len(roles) == 1 else ("mixed" if roles else ""),
                seq_start=current[0]["seq"],
                seq_end=current[-1]["seq"],
                sector=sector,
            )
            if chunk["text"]:
                chunks.append(chunk)
            current = []
            current_len = 0

        for seg in segments:
            seq = int(seg["seq"])
            speaker = (seg["speaker"] or "").strip()
            role = (seg["role"] or "").strip()
            section = (seg["section"] or "").strip()
            raw_text = (seg["text"] or "").strip()
            if not raw_text:
                continue
            prefix = f"{speaker or 'Speaker'} ({role or 'unknown'}): "
            line = prefix + raw_text
            if len(line) > MAX_CHUNK_CHARS:
                flush()
                for piece in _split_long_text(raw_text):
                    piece_chunk = _make_chunk(
                        concall, len(chunks), source_kind="segment",
                        text=f"{prefix}{piece}", section=section,
                        speaker=speaker, speakers=speaker, role=role,
                        seq_start=seq, seq_end=seq, sector=sector,
                    )
                    chunks.append(piece_chunk)
                continue
            if current and current_len + len(line) + 2 > MAX_CHUNK_CHARS:
                flush()
            current.append({
                "line": line, "seq": seq, "speaker": speaker, "role": role,
                "section": section,
            })
            current_len += len(line) + 2
        flush()
        return chunks

    # Fallback for transcripts that have no parsed speaker segments.
    full_text = (concall.get("transcript_text") or "").strip()
    for piece in _split_long_text(full_text):
        chunks.append(_make_chunk(
            concall, len(chunks), source_kind="transcript", text=piece,
            section="transcript", speaker="Unknown", speakers="Unknown",
            role="unknown", seq_start=None, seq_end=None, sector=sector,
        ))
    return chunks


# ---------------------------------------------------------------------------
# Embeddings
# ---------------------------------------------------------------------------


def embed_texts(texts: list[str], model: str = DEFAULT_EMBED_MODEL,
                host: str = OLLAMA_HOST) -> list[list[float]]:
    """Embed a list of texts with Ollama /api/embed in batches."""
    if not texts:
        return []
    url = host.rstrip("/") + "/api/embed"
    vectors: list[list[float]] = []
    last_error: Exception | None = None
    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[start:start + EMBED_BATCH_SIZE]
        body = {"model": model, "input": batch}
        for attempt in range(3):
            try:
                response = requests.post(url, json=body, timeout=180)
                response.raise_for_status()
                data = response.json()
                batch_vectors = data.get("embeddings") or []
                if len(batch_vectors) != len(batch):
                    raise RuntimeError(
                        f"embedding count mismatch: got {len(batch_vectors)} "
                        f"for {len(batch)} inputs"
                    )
                vectors.extend(batch_vectors)
                last_error = None
                break
            except Exception as error:  # noqa: BLE001 - retry network errors
                last_error = error
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
        if last_error is not None:
            raise RuntimeError(f"Ollama embedding failed: {last_error}")
    return vectors


def _vector_to_blob(vector: list[float]) -> bytes:
    import numpy as np

    return np.asarray(vector, dtype=np.float32).tobytes()


def _blob_to_vector(blob: bytes) -> list[float]:
    import numpy as np

    return np.frombuffer(blob, dtype=np.float32).astype(float).tolist()


def _chroma_collection(create: bool = True):
    import chromadb

    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    if create:
        return client.get_or_create_collection(
            COLLECTION_NAME, embedding_function=None,
            metadata={"hnsw:space": "cosine"},
        )
    try:
        return client.get_collection(COLLECTION_NAME, embedding_function=None)
    except Exception:  # noqa: BLE001 - collection may not exist yet
        return None


def _chroma_id(row: sqlite3.Row | dict[str, Any]) -> str:
    return f"c{int(row['concall_id'])}-{int(row['chunk_index'])}-{row['content_hash'][:12]}"


def _chroma_metadata(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    return {
        "concall_id": int(row["concall_id"]),
        "chunk_id": int(row["id"]),
        "symbol": str(row["symbol"]),
        "quarter_end": str(row["quarter_end"]),
        "fy": str(row["fy"] or ""),
        "quarter": str(row["quarter"] or ""),
        "sector": str(row["sector"] or ""),
        "section": str(row["section"] or ""),
        "speaker": str(row["speaker"] or ""),
        "role": str(row["role"] or ""),
        "source_kind": str(row["source_kind"] or ""),
    }


def _upsert_chroma(cid: int, rows: list[sqlite3.Row], collection) -> None:
    ids = [_chroma_id(row) for row in rows]
    try:
        collection.delete(where={"concall_id": int(cid)})
    except Exception:  # noqa: BLE001 - collection may not have the id yet
        pass
    for start in range(0, len(rows), 100):
        batch = rows[start:start + 100]
        batch_ids = ids[start:start + 100]
        collection.upsert(
            ids=batch_ids,
            embeddings=[_blob_to_vector(row["embedding"]) for row in batch],
            documents=[row["text"] for row in batch],
            metadatas=[_chroma_metadata(row) for row in batch],
        )


# ---------------------------------------------------------------------------
# Index build
# ---------------------------------------------------------------------------


def _sector_map(db: sqlite3.Connection) -> dict[str, str]:
    try:
        return {
            str(symbol).upper(): (sector or "")
            for symbol, sector in db.execute(
                "SELECT symbol, sector FROM stock_classifications"
            )
        }
    except sqlite3.Error:
        return {}


def build_index(database: Path | str = DEFAULT_DATABASE, *,
                symbols: list[str] | None = None,
                quarter_end: str | None = None,
                model: str = DEFAULT_EMBED_MODEL,
                force: bool = False,
                rebuild: bool = False,
                apply: bool = True,
                chroma_dir: Path | str | None = None) -> dict[str, Any]:
    """Chunk, embed and index concalls. Dry run unless apply=True."""
    if chroma_dir is not None:
        global CHROMA_DIR
        CHROMA_DIR = Path(chroma_dir)
    db = sqlite3.connect(str(database), timeout=120)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    started_at = _now_utc()
    run_id = db.execute(
        "INSERT INTO concall_embedding_runs (started_at, model, chunk_version, status) "
        "VALUES (?,?,?,?)",
        (started_at, model, CHUNK_VERSION, "running"),
    ).lastrowid
    db.commit()
    counts = {
        "calls": 0, "chunks_new": 0, "chunks_removed": 0,
        "chunks_embedded": 0, "chunks_skipped": 0,
    }
    try:
        symbols_upper = [s.upper() for s in (symbols or []) if s]
        where = ["t.fetch_status='ok'", "t.transcript_text IS NOT NULL"]
        params: list[Any] = []
        if symbols_upper:
            placeholders = ",".join("?" for _ in symbols_upper)
            where.append(f"UPPER(t.symbol) IN ({placeholders})")
            params.extend(symbols_upper)
        if quarter_end:
            where.append("t.quarter_end=?")
            params.append(quarter_end)
        concalls = db.execute(
            "SELECT t.id, t.symbol, t.quarter_end, t.fy, t.quarter, t.title, "
            "t.transcript_text FROM concall_transcripts t WHERE "
            + " AND ".join(where) + " ORDER BY t.symbol, t.quarter_end, t.id",
            params,
        ).fetchall()
        sectors = _sector_map(db)

        if apply and rebuild:
            db.execute("DELETE FROM concall_chunks")
            db.execute("DELETE FROM concall_chunk_fts")
            db.commit()
            try:
                import chromadb

                CHROMA_DIR.mkdir(parents=True, exist_ok=True)
                client = chromadb.PersistentClient(path=str(CHROMA_DIR))
                try:
                    client.delete_collection(COLLECTION_NAME)
                except Exception:  # noqa: BLE001 - already absent
                    pass
            except Exception:  # noqa: BLE001 - index is rebuildable
                pass

        collection = _chroma_collection() if apply else None
        for call in concalls:
            counts["calls"] += 1
            cid = int(call["id"])
            call_dict = dict(call)
            call_dict["sector"] = sectors.get(str(call["symbol"]).upper(), "")
            segments = db.execute(
                "SELECT seq, section, speaker, role, text FROM concall_segments "
                "WHERE concall_id=? ORDER BY seq",
                (cid,),
            ).fetchall()
            new_chunks = chunk_concall(call_dict, segments,
                                       sector=call_dict["sector"])
            existing = db.execute(
                "SELECT * FROM concall_chunks WHERE concall_id=? ORDER BY chunk_index",
                (cid,),
            ).fetchall()
            old_sig = [(r["content_hash"], r["chunk_version"]) for r in existing]
            new_sig = [(c["content_hash"], c["chunk_version"]) for c in new_chunks]
            changed = old_sig != new_sig

            if not apply:
                counts["chunks_new"] += len(new_chunks)
                counts["chunks_skipped"] += sum(
                    1 for r in existing
                    if r["embedding_model"] == model and r["embedding"] is not None
                )
                continue

            if changed:
                old_ids = [r["id"] for r in existing]
                if old_ids:
                    placeholders = ",".join("?" for _ in old_ids)
                    db.execute(
                        f"DELETE FROM concall_chunks WHERE id IN ({placeholders})",
                        old_ids,
                    )
                counts["chunks_removed"] += len(old_ids)
                created_at = _now_utc()
                for chunk in new_chunks:
                    db.execute(
                        """INSERT INTO concall_chunks
                           (concall_id, chunk_index, source_kind, segment_seq_start,
                            segment_seq_end, symbol, quarter_end, fy, quarter, sector,
                            section, speaker, speakers, role, text, text_chars,
                            content_hash, chunk_version, embedding, embedding_model,
                            embedding_dim, embedded_at, created_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            chunk["concall_id"], chunk["chunk_index"],
                            chunk["source_kind"], chunk["segment_seq_start"],
                            chunk["segment_seq_end"], chunk["symbol"],
                            chunk["quarter_end"], chunk["fy"], chunk["quarter"],
                            chunk["sector"], chunk["section"], chunk["speaker"],
                            chunk["speakers"], chunk["role"], chunk["text"],
                            chunk["text_chars"], chunk["content_hash"],
                            chunk["chunk_version"], None, None, None, None,
                            created_at,
                        ),
                    )
                counts["chunks_new"] += len(new_chunks)
                db.commit()

            rows = db.execute(
                "SELECT * FROM concall_chunks WHERE concall_id=? ORDER BY chunk_index",
                (cid,),
            ).fetchall()
            pending = [
                row for row in rows
                if force or row["embedding"] is None or row["embedding_model"] != model
            ]
            for start in range(0, len(pending), EMBED_BATCH_SIZE):
                batch = pending[start:start + EMBED_BATCH_SIZE]
                vectors = embed_texts([row["text"] for row in batch], model=model)
                embedded_at = _now_utc()
                for row, vector in zip(batch, vectors):
                    db.execute(
                        "UPDATE concall_chunks SET embedding=?, embedding_model=?, "
                        "embedding_dim=?, embedded_at=? WHERE id=?",
                        (_vector_to_blob(vector), model, len(vector), embedded_at,
                         int(row["id"])),
                    )
                db.commit()
                counts["chunks_embedded"] += len(batch)
            counts["chunks_skipped"] += len(rows) - len(pending)
            rows = db.execute(
                "SELECT * FROM concall_chunks WHERE concall_id=? ORDER BY chunk_index",
                (cid,),
            ).fetchall()

            # Rebuild FTS for this concall.
            db.execute("DELETE FROM concall_chunk_fts WHERE concall_id=?", (cid,))
            db.executemany(
                "INSERT INTO concall_chunk_fts (chunk_id, concall_id, text, symbol, "
                "quarter_end, sector) VALUES (?,?,?,?,?,?)",
                [
                    (int(row["id"]), cid, row["text"], row["symbol"],
                     row["quarter_end"], row["sector"] or "")
                    for row in rows
                ],
            )
            db.commit()

            if collection is not None and rows:
                expected = {_chroma_id(row) for row in rows}
                existing_ids: set[str] = set()
                try:
                    got = collection.get(where={"concall_id": cid}, include=[])
                    existing_ids = set(got.get("ids") or [])
                except Exception:  # noqa: BLE001 - treat as missing
                    existing_ids = set()
                if changed or pending or force or existing_ids != expected:
                    _upsert_chroma(cid, rows, collection)

        finished_at = _now_utc()
        db.execute(
            """UPDATE concall_embedding_runs SET finished_at=?, calls=?,
               chunks_new=?, chunks_removed=?, chunks_embedded=?, chunks_skipped=?,
               status='ok', error=NULL WHERE id=?""",
            (finished_at, counts["calls"], counts["chunks_new"],
             counts["chunks_removed"], counts["chunks_embedded"],
             counts["chunks_skipped"], run_id),
        )
        db.commit()
        return {
            "ok": True, "applied": apply, "rebuild": rebuild, "force": force,
            "model": model, "chunk_version": CHUNK_VERSION,
            "chroma_dir": str(CHROMA_DIR), "run_id": run_id, **counts,
        }
    except Exception as error:
        db.execute(
            "UPDATE concall_embedding_runs SET finished_at=?, status='error', "
            "error=? WHERE id=?",
            (_now_utc(), str(error), run_id),
        )
        db.commit()
        raise
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


def _fts_query(question: str) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for word in re.findall(r"[a-z0-9]+", (question or "").lower()):
        if len(word) < 2 or word in STOP_WORDS or word in seen:
            continue
        seen.add(word)
        tokens.append(word)
        if len(tokens) >= 12:
            break
    return " OR ".join(f'"{token}"' for token in tokens)


def _symbols_in_question(db: sqlite3.Connection, question: str) -> list[str]:
    """Return symbols named in a question, in the order they appear."""
    text = (question or "").lower()
    if not text:
        return []
    known = {
        str(row[0]).upper()
        for row in db.execute(
            "SELECT DISTINCT symbol FROM concall_chunks "
            "WHERE symbol IS NOT NULL AND symbol<>''"
        )
    }
    names: dict[str, str] = {symbol.lower(): symbol for symbol in known}
    for alias, symbol in SYMBOL_ALIASES.items():
        if symbol in known:
            names[alias.lower()] = symbol
    found: list[tuple[int, str]] = []
    for name, symbol in sorted(names.items(), key=lambda item: -len(item[0])):
        match = re.search(
            r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", text
        )
        if match:
            found.append((match.start(), symbol))
    ordered: list[str] = []
    seen: set[str] = set()
    for _, symbol in sorted(found, key=lambda item: item[0]):
        if symbol not in seen:
            seen.add(symbol)
            ordered.append(symbol)
    return ordered


def _filter_where(symbol: str | None, quarter_end: str | None,
                  sector: str | None) -> tuple[dict[str, Any] | None, list[str], list[Any]]:
    conditions: dict[str, str] = {}
    sql: list[str] = []
    params: list[Any] = []
    if symbol:
        symbol = symbol.upper()
        conditions["symbol"] = symbol
        sql.append("c.symbol=?")
        params.append(symbol)
    if quarter_end:
        conditions["quarter_end"] = quarter_end
        sql.append("c.quarter_end=?")
        params.append(quarter_end)
    if sector:
        conditions["sector"] = sector
        sql.append("c.sector=?")
        params.append(sector)
    if not conditions:
        where = None
    elif len(conditions) == 1:
        where = conditions
    else:
        where = {"$and": [{k: v} for k, v in conditions.items()]}
    return where, sql, params


def _chunks_by_ids(db: sqlite3.Connection, ids: list[int]) -> dict[int, sqlite3.Row]:
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = db.execute(
        "SELECT c.*, t.source_url, t.title FROM concall_chunks c "
        "LEFT JOIN concall_transcripts t ON t.id=c.concall_id "
        f"WHERE c.id IN ({placeholders})",
        ids,
    ).fetchall()
    return {int(row["id"]): row for row in rows}


def retrieve(question: str, database: Path | str = DEFAULT_DATABASE, *,
             symbol: str | None = None, quarter_end: str | None = None,
             sector: str | None = None, k: int = 6, mode: str = "hybrid",
             embed_model: str = DEFAULT_EMBED_MODEL,
             chroma_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Find the best chunks with SQL filters, FTS5 keywords and vector search."""
    import numpy as np

    if chroma_dir is not None:
        global CHROMA_DIR
        CHROMA_DIR = Path(chroma_dir)
    db = sqlite3.connect(str(database), timeout=60)
    db.row_factory = sqlite3.Row
    detected_symbols = [] if symbol else _symbols_in_question(db, question)
    if len(detected_symbols) > 1:
        db.close()
        per_symbol = max(2, k // len(detected_symbols) + 1)
        groups = {
            one: retrieve(
                question, database=database, symbol=one,
                quarter_end=quarter_end, sector=sector, k=per_symbol,
                mode=mode, embed_model=embed_model, chroma_dir=chroma_dir,
            )
            for one in detected_symbols
        }
        combined: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        index = 0
        while len(combined) < k and any(
            index < len(items) for items in groups.values()
        ):
            for one in detected_symbols:
                items = groups[one]
                if index >= len(items):
                    continue
                hit = items[index]
                if hit["id"] in seen_ids:
                    continue
                seen_ids.add(hit["id"])
                combined.append(hit)
                if len(combined) >= k:
                    break
            index += 1
        return combined[:k]
    where, sql_filters, sql_params = _filter_where(symbol, quarter_end, sector)
    vector_rank: dict[int, int] = {}
    keyword_rank: dict[int, int] = {}

    if mode in ("hybrid", "vector"):
        try:
            collection = _chroma_collection(create=False)
            total = collection.count() if collection is not None else 0
            if collection is not None and total > 0:
                query_vector = embed_texts([question], model=embed_model)[0]
                n_results = min(max(k * 4, 20), total)
                got = collection.query(
                    query_embeddings=[query_vector],
                    n_results=n_results,
                    where=where,
                    include=["metadatas", "distances"],
                )
                ids = (got.get("ids") or [[]])[0]
                metas = (got.get("metadatas") or [[]])[0]
                rank = 0
                for meta in metas:
                    try:
                        chunk_id = int(meta.get("chunk_id"))
                    except (TypeError, ValueError):
                        continue
                    rank += 1
                    vector_rank.setdefault(chunk_id, rank)
                    if rank >= n_results:
                        break
        except Exception:  # noqa: BLE001 - fall back to keyword search
            vector_rank = {}

    if mode in ("hybrid", "keyword"):
        fts = _fts_query(question)
        if fts:
            try:
                sql = (
                    "SELECT concall_chunk_fts.chunk_id "
                    "FROM concall_chunk_fts "
                    "JOIN concall_chunks c ON c.id=concall_chunk_fts.chunk_id "
                    "WHERE concall_chunk_fts MATCH ?"
                )
                for condition in sql_filters:
                    sql += " AND " + condition
                sql += " ORDER BY bm25(concall_chunk_fts) LIMIT ?"
                rows = db.execute(
                    sql, [fts] + sql_params + [max(k * 4, 20)]
                ).fetchall()
                for rank, row in enumerate(rows, start=1):
                    keyword_rank.setdefault(int(row[0]), rank)
            except sqlite3.Error:
                keyword_rank = {}

    scores: dict[int, float] = {}
    for chunk_id, rank in vector_rank.items():
        scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)
    for chunk_id, rank in keyword_rank.items():
        scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)
    if not scores and mode == "keyword":
        db.close()
        return []
    rows = _chunks_by_ids(db, list(scores))
    query_symbols = [symbol] if symbol else detected_symbols
    terms = _retrieval_terms(question, query_symbols)
    phrases = [
        " ".join(terms[index:index + 2])
        for index in range(max(0, len(terms) - 1))
    ]
    boosted: dict[int, float] = {}
    for chunk_id, base_score in scores.items():
        row = rows.get(chunk_id)
        if row is None:
            continue
        text = (row["text"] or "").lower()
        bonus = 0.0
        if terms:
            counts = sum(text.count(term) for term in terms)
            bonus += min(counts, 6) * 0.003
            for phrase in phrases:
                pattern = (
                    r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])"
                )
                if re.search(pattern, text):
                    bonus += 0.02
                    break
        boosted[chunk_id] = base_score + bonus
    top_ids = [
        chunk_id for chunk_id, _ in
        sorted(boosted.items(), key=lambda item: item[1], reverse=True)[:max(1, k)]
    ]
    hits: list[dict[str, Any]] = []
    for chunk_id in top_ids:
        row = rows.get(chunk_id)
        if row is None:
            continue
        hits.append({
            "id": int(row["id"]),
            "concall_id": int(row["concall_id"]),
            "chunk_index": int(row["chunk_index"]),
            "symbol": row["symbol"],
            "quarter_end": row["quarter_end"],
            "fy": row["fy"],
            "quarter": row["quarter"],
            "sector": row["sector"],
            "section": row["section"],
            "speaker": row["speaker"],
            "role": row["role"],
            "source_kind": row["source_kind"],
            "source_url": row["source_url"],
            "title": row["title"],
            "text": row["text"],
            "score": round(boosted[chunk_id], 6),
            "vector_rank": vector_rank.get(chunk_id),
            "keyword_rank": keyword_rank.get(chunk_id),
        })
    db.close()
    return hits


# ---------------------------------------------------------------------------
# Answer generation
# ---------------------------------------------------------------------------


def _chat_json(system: str, user: str, schema: dict[str, Any],
               model: str, host: str = OLLAMA_HOST) -> dict[str, Any]:
    url = host.rstrip("/") + "/api/chat"
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "format": schema,
        "think": False,
        "options": {"temperature": 0, "num_ctx": 8192},
    }
    response = requests.post(url, json=body, timeout=300)
    response.raise_for_status()
    raw = response.json()
    content = raw.get("message", {}).get("content", "")
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        raise RuntimeError(f"Model did not return JSON: {content[:500]}")


def answer_question(question: str, database: Path | str = DEFAULT_DATABASE, *,
                    symbol: str | None = None,
                    quarter_end: str | None = None,
                    sector: str | None = None,
                    k: int = 6, mode: str = "hybrid",
                    model: str = DEFAULT_CHAT_MODEL,
                    embed_model: str = DEFAULT_EMBED_MODEL,
                    chroma_dir: Path | str | None = None,
                    write_log: bool = True) -> dict[str, Any]:
    """Answer one question from retrieved concall chunks with sources."""
    started = time.time()
    question = (question or "").strip()
    result: dict[str, Any] = {
        "question": question,
        "answer": "",
        "found": False,
        "sources": [],
        "candidates": [],
        "model": model,
        "embedding_model": embed_model,
        "mode": mode,
        "filters": {"symbol": symbol, "quarter_end": quarter_end, "sector": sector},
        "error": None,
    }
    if not question:
        result["error"] = "question is required"
        return result
    hits = retrieve(
        question, database=database, symbol=symbol, quarter_end=quarter_end,
        sector=sector, k=k, mode=mode, embed_model=embed_model,
        chroma_dir=chroma_dir,
    )
    result["candidates"] = [
        {
            "chunk_id": hit["id"], "symbol": hit["symbol"],
            "quarter_end": hit["quarter_end"], "section": hit["section"],
            "speaker": hit["speaker"], "role": hit["role"],
            "score": hit["score"], "vector_rank": hit["vector_rank"],
            "keyword_rank": hit["keyword_rank"],
        }
        for hit in hits
    ]
    if not hits:
        result["answer"] = "Not found in the concall excerpts."
        if write_log:
            _write_query_log(database, result, started)
        return result

    context_parts: list[str] = []
    for hit in hits:
        text = _excerpt_for_question(hit["text"], question)
        context_parts.append(
            f"[C{hit['id']}] {hit['symbol']} {hit['quarter_end']} | "
            f"speaker: {hit['speaker'] or 'Unknown'} ({hit['role'] or 'unknown'}) | "
            f"section: {hit['section'] or 'transcript'}\n{text}"
        )
    user = "QUESTION:\n" + question + "\n\nEXCERPTS:\n" + "\n\n".join(context_parts)
    try:
        model_result = _chat_json(ASK_SYSTEM, user, ASK_SCHEMA, model)
    except Exception as error:  # noqa: BLE001 - report the model failure
        result["error"] = str(error)
        if write_log:
            _write_query_log(database, result, started)
        return result

    answer = str(model_result.get("answer") or "").strip()
    found = bool(model_result.get("found", True))
    if "not found in the concall excerpts" in answer.lower():
        found = False
    if not answer:
        answer = "Not found in the concall excerpts."
        found = False
    by_tag = {f"C{hit['id']}": hit for hit in hits}
    sources: list[dict[str, Any]] = []
    for item in model_result.get("sources") or []:
        if not isinstance(item, dict):
            continue
        tag = re.sub(r"[^A-Z0-9]", "", str(item.get("source") or "").upper())
        quote = str(item.get("quote") or "").strip()
        hit = by_tag.get(tag)
        if hit is None:
            sources.append({
                "tag": tag or None, "chunk_id": None, "quote": quote or None,
                "quote_found": False, "source_in_context": False,
            })
            continue
        verified = _quote_found(quote, hit["text"])
        sources.append({
            "tag": tag,
            "chunk_id": hit["id"],
            "symbol": hit["symbol"],
            "quarter_end": hit["quarter_end"],
            "speaker": hit["speaker"],
            "role": hit["role"],
            "section": hit["section"],
            "source_url": hit["source_url"],
            "quote": quote if verified else None,
            "model_quote": quote or None,
            "quote_found": verified,
            "source_in_context": True,
        })
    result.update({"answer": answer, "found": found, "sources": sources})
    if not found and k < RETRY_TOP_K and _should_retry(question, hits):
        retry = answer_question(
            question, database=database, symbol=symbol,
            quarter_end=quarter_end, sector=sector,
            k=RETRY_TOP_K, mode=mode, model=model,
            embed_model=embed_model, chroma_dir=chroma_dir,
            write_log=write_log,
        )
        retry["retried_with_k"] = RETRY_TOP_K
        return retry
    if write_log:
        _write_query_log(database, result, started)
    return result


def _write_query_log(database: Path | str, result: dict[str, Any],
                     started: float) -> None:
    try:
        db = sqlite3.connect(str(database), timeout=60)
        try:
            ensure_schema(db)
            db.execute(
                """INSERT INTO concall_rag_queries
                   (asked_at, question, filters_json, mode, embed_model, model,
                    found, answer, sources_json, hits_json, elapsed_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    _now_utc(), result["question"],
                    json.dumps(result.get("filters"), ensure_ascii=False,
                               separators=(",", ":")),
                    result["mode"], result["embedding_model"], result["model"],
                    1 if result.get("found") else 0, result.get("answer"),
                    json.dumps(result.get("sources"), ensure_ascii=False,
                               separators=(",", ":")),
                    json.dumps(result.get("candidates"), ensure_ascii=False,
                               separators=(",", ":")),
                    int((time.time() - started) * 1000),
                ),
            )
            db.commit()
        finally:
            db.close()
    except sqlite3.Error:
        pass


# ---------------------------------------------------------------------------
# Per-company map-reduce summary
# ---------------------------------------------------------------------------

MAP_SYSTEM = (
    "You read earnings-call excerpts and extract key facts. "
    "Return JSON only. List 3 to 6 short factual bullet points. "
    "Keep numbers, guidance, and risks. Do not invent facts."
)

MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "points": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["points"],
}

REDUCE_SYSTEM = (
    "You write a concise earnings-call summary from bullet points. "
    "Return JSON only. The summary is under 250 words. "
    "Use these sections: Tone, What management said, Guidance, Topics, Risks. "
    "Use only the given points. Do not invent facts."
)

REDUCE_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
}

MAP_BATCH_CHARS = 7000
POINTS_PER_REDUCE = 40


def _map_points(texts: list[str], model: str) -> list[str]:
    """Extract bullet points from one batch of chunk texts."""
    joined = "\n\n".join(texts)
    if len(joined) > MAP_BATCH_CHARS:
        joined = joined[:MAP_BATCH_CHARS]
    try:
        result = _chat_json(
            MAP_SYSTEM,
            "EXCERPTS:\n" + joined,
            MAP_SCHEMA,
            model,
        )
    except Exception:  # noqa: BLE001 - skip a failed batch
        return []
    points = result.get("points") or []
    return [str(item).strip() for item in points if str(item).strip()]


def _reduce_points(points: list[str], model: str) -> str:
    """Reduce bullet points into one summary string."""
    if not points:
        return ""
    # First pass: condense large point lists into intermediate summaries.
    intermediate: list[str] = []
    for start in range(0, len(points), POINTS_PER_REDUCE):
        batch = points[start:start + POINTS_PER_REDUCE]
        bullet_text = "\n".join(f"- {point}" for point in batch)
        try:
            result = _chat_json(
                REDUCE_SYSTEM,
                "POINTS:\n" + bullet_text,
                REDUCE_SCHEMA,
                model,
            )
        except Exception:  # noqa: BLE001 - keep the points as fallback
            intermediate.append(bullet_text)
            continue
        summary = str(result.get("summary") or "").strip()
        intermediate.append(summary if summary else bullet_text)
    if len(intermediate) == 1:
        return intermediate[0]
    # Final pass over intermediate summaries.
    combined = "\n\n".join(intermediate)
    try:
        result = _chat_json(
            REDUCE_SYSTEM,
            "POINTS:\n" + combined,
            REDUCE_SCHEMA,
            model,
        )
    except Exception:  # noqa: BLE001 - return the combined text
        return combined
    summary = str(result.get("summary") or "").strip()
    return summary if summary else combined


def summarize_company(database: Path | str = DEFAULT_DATABASE, *,
                      symbol: str, quarter_end: str | None = None,
                      model: str = DEFAULT_CHAT_MODEL,
                      apply: bool = False) -> dict[str, Any]:
    """Build a per-company summary by map-reduce over its RAG chunks."""
    symbol = (symbol or "").strip().upper()
    result: dict[str, Any] = {
        "symbol": symbol,
        "quarter_end": quarter_end,
        "summary": "",
        "points": [],
        "chunk_count": 0,
        "model": model,
        "apply": apply,
        "error": None,
    }
    if not symbol:
        result["error"] = "symbol is required"
        return result
    db = sqlite3.connect(str(database), timeout=60)
    db.row_factory = sqlite3.Row
    try:
        ensure_schema(db)
        if quarter_end is None:
            row = db.execute(
                "SELECT quarter_end FROM concall_chunks WHERE symbol = ? "
                "ORDER BY quarter_end DESC LIMIT 1",
                (symbol,),
            ).fetchone()
            if row is None:
                result["error"] = f"no chunks for {symbol}"
                return result
            quarter_end = row["quarter_end"]
        result["quarter_end"] = quarter_end
        rows = db.execute(
            "SELECT text FROM concall_chunks WHERE symbol = ? "
            "AND quarter_end = ? ORDER BY chunk_index ASC",
            (symbol, quarter_end),
        ).fetchall()
        texts = [str(row["text"] or "") for row in rows if row["text"]]
        result["chunk_count"] = len(texts)
        if not texts:
            result["error"] = f"no chunks for {symbol} {quarter_end}"
            return result
        # Map stage: one LLM call per batch of chunks.
        all_points: list[str] = []
        batch: list[str] = []
        batch_chars = 0
        for text in texts:
            if batch and batch_chars + len(text) > MAP_BATCH_CHARS:
                all_points.extend(_map_points(batch, model))
                batch = []
                batch_chars = 0
            batch.append(text)
            batch_chars += len(text)
        if batch:
            all_points.extend(_map_points(batch, model))
        # Dedupe while keeping order.
        seen: set[str] = set()
        points: list[str] = []
        for point in all_points:
            key = point.lower()
            if key in seen:
                continue
            seen.add(key)
            points.append(point)
        result["points"] = points
        summary = _reduce_points(points, model)
        result["summary"] = summary
        if apply and summary:
            db.execute(
                "INSERT OR REPLACE INTO concall_rag_summary "
                "(symbol, quarter_end, summary, points_json, model, "
                "chunk_count, generated_at) VALUES (?,?,?,?,?,?,?)",
                (
                    symbol, quarter_end, summary,
                    json.dumps(points, ensure_ascii=False),
                    model, len(texts), _now_utc(),
                ),
            )
            db.commit()
    finally:
        db.close()
    return result


def cmd_summarize(args: argparse.Namespace) -> int:
    result = summarize_company(
        database=args.database,
        symbol=args.symbol,
        quarter_end=args.quarter_end,
        model=args.model,
        apply=args.apply,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0 if not result.get("error") else 1



# ---------------------------------------------------------------------------
# Status and CLI
# ---------------------------------------------------------------------------


def status(database: Path | str = DEFAULT_DATABASE) -> dict[str, Any]:
    db = sqlite3.connect(str(database), timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    out: dict[str, Any] = {
        "database": str(database),
        "chroma_dir": str(CHROMA_DIR),
        "compact_exists": Path(str(database) + "-wal").exists(),
    }
    out["nifty500_latest"] = db.execute(
        "SELECT snapshot_date, COUNT(*) rows FROM index_constituents "
        "WHERE index_name=? GROUP BY snapshot_date ORDER BY snapshot_date DESC LIMIT 1",
        (NIFTY500_INDEX,),
    ).fetchone()
    out["nifty500_latest"] = (
        dict(out["nifty500_latest"]) if out["nifty500_latest"] else None
    )
    out["concall_symbols"] = db.execute(
        "SELECT COUNT(DISTINCT symbol) FROM concall_transcripts WHERE fetch_status='ok'"
    ).fetchone()[0]
    out["concall_transcripts"] = db.execute(
        "SELECT COUNT(*) FROM concall_transcripts WHERE fetch_status='ok'"
    ).fetchone()[0]
    out["chunks"] = db.execute("SELECT COUNT(*) FROM concall_chunks").fetchone()[0]
    out["embedded"] = db.execute(
        "SELECT COUNT(*) FROM concall_chunks WHERE embedding IS NOT NULL"
    ).fetchone()[0]
    out["chunk_symbols"] = db.execute(
        "SELECT COUNT(DISTINCT symbol) FROM concall_chunks"
    ).fetchone()[0]
    out["chunk_quarters"] = db.execute(
        "SELECT COUNT(DISTINCT quarter_end) FROM concall_chunks"
    ).fetchone()[0]
    out["fts_rows"] = db.execute(
        "SELECT COUNT(*) FROM concall_chunk_fts"
    ).fetchone()[0]
    out["last_run"] = db.execute(
        "SELECT * FROM concall_embedding_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    out["last_run"] = dict(out["last_run"]) if out["last_run"] else None
    out["chroma_count"] = None
    try:
        collection = _chroma_collection(create=False)
        if collection is not None:
            out["chroma_count"] = collection.count()
    except Exception as error:  # noqa: BLE001 - report index health
        out["chroma_error"] = str(error)
    db.close()
    return out


def cmd_nifty500(args: argparse.Namespace) -> int:
    result = fetch_nifty500(args.database, apply=args.apply)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    result = build_index(
        args.database, symbols=args.symbols, quarter_end=args.quarter,
        model=args.embed_model, force=args.force, rebuild=args.rebuild,
        apply=args.apply,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not args.apply:
        print("Dry run. Add --apply to write chunks and embeddings.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    print(json.dumps(status(args.database), indent=2, ensure_ascii=False))
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    hits = retrieve(
        args.question, args.database, symbol=args.symbol,
        quarter_end=args.quarter, sector=args.sector, k=args.top,
        mode=args.mode, embed_model=args.embed_model,
    )
    print(f"Question: {args.question}")
    print(f"Hits: {len(hits)}")
    for hit in hits:
        ranks = []
        if hit["vector_rank"]:
            ranks.append(f"vec={hit['vector_rank']}")
        if hit["keyword_rank"]:
            ranks.append(f"kw={hit['keyword_rank']}")
        print(
            f"- [C{hit['id']}] {hit['symbol']} {hit['quarter_end']} | "
            f"{hit['section']} | {hit['speaker'] or 'Unknown'} | "
            f"score={hit['score']} {' '.join(ranks)}\n  "
            + " ".join((hit["text"] or "").split())[:400]
        )
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    try:
        result = answer_question(
            args.question, args.database, symbol=args.symbol,
            quarter_end=args.quarter, sector=args.sector, k=args.top,
            mode=args.mode, model=args.model, embed_model=args.embed_model,
        )
    except Exception as error:  # noqa: BLE001 - report to user
        print(f"Error: {error}", file=sys.stderr)
        return 1
    if result.get("error"):
        print(f"Error: {result['error']}", file=sys.stderr)
        return 1
    print(f"Q: {result['question']}")
    print(f"A: {result['answer']}")
    if args.show_candidates:
        for item in result["candidates"]:
            print(
                f"   candidate C{item['chunk_id']} {item['symbol']} "
                f"{item['quarter_end']} {item['section']} score={item['score']}"
            )
    for item in result["sources"]:
        if item.get("quote_found"):
            print(
                f"   [{item['tag']}] {item.get('symbol')} "
                f"{item.get('quarter_end')} \"{item['quote']}\""
            )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    sub = parser.add_subparsers(dest="command", required=True)

    nifty = sub.add_parser("nifty500", help="fetch Nifty 500 constituents")
    nifty.add_argument("--apply", action="store_true")
    nifty.set_defaults(func=cmd_nifty500)

    build = sub.add_parser("build", help="chunk, embed and index concalls")
    build.add_argument("--symbols", nargs="*", default=None)
    build.add_argument("--quarter")
    build.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL)
    build.add_argument("--force", action="store_true")
    build.add_argument("--rebuild", action="store_true")
    build.add_argument("--apply", action="store_true")
    build.set_defaults(func=cmd_build)

    stat = sub.add_parser("status", help="show RAG index status")
    stat.set_defaults(func=cmd_status)

    search = sub.add_parser("search", help="search chunks")
    search.add_argument("question")
    search.add_argument("--symbol")
    search.add_argument("--quarter")
    search.add_argument("--sector")
    search.add_argument("--top", type=int, default=8)
    search.add_argument("--mode", choices=("hybrid", "vector", "keyword"), default="hybrid")
    search.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL)
    search.set_defaults(func=cmd_search)

    ask = sub.add_parser("ask", help="answer from retrieved chunks")
    ask.add_argument("question")
    ask.add_argument("--symbol")
    ask.add_argument("--quarter")
    ask.add_argument("--sector")
    ask.add_argument("--top", type=int, default=6)
    ask.add_argument("--mode", choices=("hybrid", "vector", "keyword"), default="hybrid")
    ask.add_argument("--model", default=DEFAULT_CHAT_MODEL)
    ask.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL)
    ask.add_argument("--show-candidates", action="store_true")
    ask.set_defaults(func=cmd_ask)

    summarize = sub.add_parser("summarize", help="map-reduce summary for one company")
    summarize.add_argument("--symbol", required=True)
    summarize.add_argument("--quarter")
    summarize.add_argument("--model", default=DEFAULT_CHAT_MODEL)
    summarize.add_argument("--apply", action="store_true")
    summarize.set_defaults(func=cmd_summarize, quarter_end=None)

    args = parser.parse_args()
    if getattr(args, "quarter", None) is not None and getattr(args, "quarter_end", None) is None:
        args.quarter_end = args.quarter
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
