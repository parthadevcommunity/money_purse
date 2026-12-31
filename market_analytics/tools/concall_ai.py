"""Label concall Q&A and extract goals, topics, and sentiment with an LLM.

Uses a local Ollama model by default (``OLLAMA_HOST``, ``OLLAMA_MODEL``,
default ``qwen3:8b``). No API key is needed. Every row records the model
and the time it was made. Setup: see ``docs/local-llm-setup.md``.

Tables:

- ``concall_qa_labels``: one label per analyst question and answer:
  ``answered``, ``partial``, or ``not_answered``, with a reason and a quote.
- ``concall_commitments``: forward-looking management commitments/goals,
  with a quote from the transcript.
- ``concall_topic_stance``: one row per call and topic (positive, negative,
  or neutral) to compare across quarters.
- ``concall_summary``: overall tone of the call and its main points.
- ``concall_comparisons``: one saved two-stock comparison: the model JSON,
  the dossiers it was given, and a Markdown report.

A quote that is not found word for word in the source text is dropped from
the quote column and kept in ``raw_json``. A failed LLM call is printed and
is not written as a labelled row.

Dry run is the default. Add ``--apply`` to write rows.

    python3 -m market_analytics.tools.concall_ai qa --symbol TCS --quarter 2026-09-30 --apply
    python3 -m market_analytics.tools.concall_ai extract --symbol TCS --quarter 2026-09-30 --apply
    python3 -m market_analytics.tools.concall_ai ask --symbol TCS --quarter 2026-09-30 --question "what did they say about margins?"
    python3 -m market_analytics.tools.concall_ai dossier --symbols TCS
    python3 -m market_analytics.tools.concall_ai compare --symbols TCS INFY --apply
    python3 -m market_analytics.tools.concall_ai show --symbol TCS

``compare`` needs saved summary, commitments and Q&A labels for both symbols.
It reads only those rows, not full transcripts, so two dossiers fit in a local
model context. Q&A counts and the Q&A rating come from the stored labels, not
from the model.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
LM_STUDIO_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
CHAT_URL = LM_STUDIO_HOST + "/api/chat"

QA_LABELS = ("answered", "partial", "not_answered")
STANCES = ("positive", "negative", "neutral")
SENTIMENTS = ("positive", "neutral", "negative")
DIRECTIONS = ("higher", "lower", "maintain", "reach", "cut", "none")
CATEGORIES = (
    "growth", "margin", "capex", "debt", "dividend_buyback", "hiring",
    "demand", "product", "cost", "capital_allocation", "other",
)
QA_SYSTEM = (
    "You label analyst questions from an Indian company earnings call.\n"
    "Given one QUESTION and the MANAGEMENT ANSWER, pick one label:\n"
    "- answered: management clearly addresses the main question and responds directly.\n"
    "- partial: management answers only part of it, answers a different question, "
    "or gives a vague side response.\n"
    "- not_answered: management does not address the question, declines, or gives a non-answer.\n"
    "Use only the answer text. Do not guess.\n"
    "reason: one short sentence that explains the label.\n"
    "quote: a short exact quote copied from the ANSWER (10 to 25 words), or null.\n"
    "Return JSON only."
)
QA_SCHEMA = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": list(QA_LABELS)},
        "reason": {"type": "string"},
        "quote": {"type": "string", "nullable": True},
    },
    "required": ["label", "reason"],
}
EXTRACT_SYSTEM = (
    "You read an excerpt from an Indian company earnings call transcript.\n"
    "The excerpt is management speaking.\n"
    "1. commitments: forward-looking goals, targets, guidance, promises or clear plans "
    "that management says will happen in the future (for example 'we expect margin to "
    "improve', 'we plan to add capacity', 'we will hire 2,000 people').\n"
    "Skip past results, general statements of focus, and marketing language without a "
    "concrete action or number.\n"
    "For each commitment return: quote (exact words copied from the excerpt, 10 to 30 "
    "words, no ellipsis), metric (short name), target_text (the goal in simple words), "
    "value (number or null), unit ('%', 'INR crore', 'bps', 'count', null), "
    "target_period (for example 'FY27', 'Q3 FY27', 'medium term', or null), direction "
    "(higher, lower, maintain, reach, cut, none), category (growth, margin, capex, "
    "debt, dividend_buyback, hiring, demand, product, cost, capital_allocation, other). "
    "Max 6 commitments.\n"
    "2. topics: the main topics discussed here and management's stance on each: "
    "topic (short lower-case name, for example 'demand', 'margin', 'capex', 'pricing', "
    "'ai', 'hiring', 'capital_allocation'), stance (positive, negative, neutral), "
    "summary (one short sentence), quote (exact words copied from the excerpt). "
    "Max 5 topics.\n"
    "3. risks: up to 3 risks, concerns or uncertainties that management mentions "
    "(for example competition, pricing pressure, delays, client spend cuts, "
    "regulation). One short sentence each. Do not invent facts.\n"
    "4. chunk_summary: 3 to 5 short sentences about what management said in this "
    "excerpt. Do not start a sentence with 'The excerpt'. Do not add facts that "
    "are not in the excerpt.\n"
    "If there is nothing to report, return empty lists. Return JSON only."
)
EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "commitments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "quote": {"type": "string"},
                    "metric": {"type": "string"},
                    "target_text": {"type": "string"},
                    "value": {"type": "number", "nullable": True},
                    "unit": {"type": "string", "nullable": True},
                    "target_period": {"type": "string", "nullable": True},
                    "direction": {"type": "string", "enum": list(DIRECTIONS)},
                    "category": {"type": "string", "enum": list(CATEGORIES)},
                },
                "required": ["quote", "metric", "target_text", "direction", "category"],
            },
        },
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "stance": {"type": "string", "enum": list(STANCES)},
                    "summary": {"type": "string"},
                    "quote": {"type": "string", "nullable": True},
                },
                "required": ["topic", "stance", "summary"],
            },
        },
        "risks": {"type": "array", "items": {"type": "string"}},
        "chunk_summary": {"type": "string"},
    },
    "required": ["commitments", "topics", "chunk_summary"],
}
SUMMARY_SYSTEM = (
    "You write a long and detailed call summary for an Indian company earnings call.\n"
    "Use only the provided extracted items, transcript excerpt, and Q&A label counts. "
    "Do not add facts that are not in the provided text.\n"
    "Return: sentiment (positive, neutral, negative) for the overall management tone; "
    "summary (a detailed summary of about 2 pages, roughly 20 to 30 simple sentences, "
    "covering financial performance, outlook, key decisions, capital allocation, risks, "
    "and Q&A highlights); "
    "positives (up to 8 short strings); negatives (up to 8 short strings); "
    "risks (up to 8 short strings); quote (one exact quote from the provided "
    "items, or null). Return JSON only."
)
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "sentiment": {"type": "string", "enum": list(SENTIMENTS)},
        "summary": {"type": "string"},
        "positives": {"type": "array", "items": {"type": "string"}},
        "negatives": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}},
        "quote": {"type": "string", "nullable": True},
    },
    "required": ["sentiment", "summary"],
}

ASK_SYSTEM = (
    "You answer a question about an Indian company earnings call using ONLY the "
    "provided excerpts.\n"
    "Each excerpt starts with a source tag such as [QA 5] or [TURN 12] and its quarter.\n"
    "Read all excerpts first. If any excerpt answers the question, use it.\n"
    "If the excerpts do not contain the answer, set found=false and answer exactly "
    "'Not found in the call.' Do not guess.\n"
    "answer: 1 to 4 simple sentences that state what management said.\n"
    "sources: up to 3 items that support the answer. source is the tag text without "
    "brackets (for example 'QA 5'). quote is 8 to 30 words copied word for word from "
    "that excerpt, with no ellipsis.\n"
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
STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "what", "did", "does", "was",
    "were", "are", "is", "about", "from", "have", "has", "had", "they", "them",
    "their", "there", "say", "said", "tell", "told", "any", "can", "could", "will",
    "would", "should", "how", "why", "when", "where", "which", "who", "you", "your",
    "company", "management", "concall", "call", "quarter", "quarterly", "earnings",
    "in", "on", "at", "to", "of", "a", "an", "or", "be", "by", "as", "it", "its",
    "we", "our", "us", "do", "not", "no", "but", "if", "so", "than", "then",
}

COMPARE_SYSTEM = (
    "You compare two Indian company earnings calls, stock A and stock B.\n"
    "Use ONLY the facts, figures, and quotes in the two dossiers.\n"
    "Never invent a number, a quote, a quarter, or an event.\n"
    "If a field is missing from a dossier, say that the evidence is missing "
    "and pick the rating that fits.\n"
    "Write short, simple sentences. No marketing words.\n"
    "stock_a and stock_b each need:\n"
    "- executive_summary: 4 to 6 sentences on the latest call.\n"
    "- pros and cons: 3 to 6 items each, every item tied to a dossier fact or quote.\n"
    "- execution_and_trust: compare what management promised in older quarters "
    "with what the latest quarter shows. Use exact figures and quotes. "
    "If the commitments cover only one quarter, rate insufficient_history.\n"
    "- tough_questions_handling: read qa.total_labelled first. If it is 0, "
    "rate insufficient_data. Else rate transparent, mixed, or evasive from the "
    "counts and the partial or not_answered samples. Say how management "
    "answered the pushback.\n"
    "- growth_confidence: separate concrete targets, capex and order book talk "
    "from vague hedging.\n"
    "head_to_head_verdict compares the two on execution trust, Q&A transparency, "
    "and growth conviction, then gives a short overall takeaway.\n"
    "Each verdict field needs 2 to 4 full sentences that name both symbols and "
    "cite the ratings or figures. A bare ticker is not an answer.\n"
    "If both stocks have the same rating, say the evidence is too thin to "
    "choose. Do not pick a winner without evidence.\n"
    "Name each stock by its ticker symbol in every sentence. "
    "Never write 'stock A' or 'stock B'.\n"
    "Return JSON only."
)

_RATING_TRUST = ["high", "medium", "low", "insufficient_history"]
_RATING_QA = ["transparent", "mixed", "evasive", "insufficient_data"]
_RATING_GROWTH = ["high", "moderate", "cautious"]


def _compare_stock_schema(trust: list[str], qa: list[str],
                          growth: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "executive_summary": {"type": "string"},
            "pros": {"type": "array", "items": {"type": "string"}},
            "cons": {"type": "array", "items": {"type": "string"}},
            "execution_and_trust": {
                "type": "object",
                "properties": {
                    "rating": {"type": "string", "enum": trust},
                    "evidence": {"type": "string"},
                },
                "required": ["rating", "evidence"],
            },
            "tough_questions_handling": {
                "type": "object",
                "properties": {
                    "rating": {"type": "string", "enum": qa},
                    "qa_stats": {"type": "string"},
                    "evidence": {"type": "string"},
                },
                "required": ["rating", "qa_stats", "evidence"],
            },
            "growth_confidence": {
                "type": "object",
                "properties": {
                    "rating": {"type": "string", "enum": growth},
                    "evidence": {"type": "string"},
                },
                "required": ["rating", "evidence"],
            },
        },
        "required": ["executive_summary", "pros", "cons",
                     "execution_and_trust", "tough_questions_handling",
                     "growth_confidence"],
    }


COMPARE_SCHEMA = {
    "type": "object",
    "properties": {
        "stock_a": _compare_stock_schema(_RATING_TRUST, _RATING_QA, _RATING_GROWTH),
        "stock_b": _compare_stock_schema(_RATING_TRUST, _RATING_QA, _RATING_GROWTH),
        "head_to_head_verdict": {
            "type": "object",
            "properties": {
                "stronger_execution_trust": {"type": "string"},
                "better_qa_transparency": {"type": "string"},
                "stronger_growth_conviction": {"type": "string"},
                "overall_takeaway": {"type": "string"},
            },
            "required": ["stronger_execution_trust", "better_qa_transparency",
                         "stronger_growth_conviction", "overall_takeaway"],
        },
    },
    "required": ["stock_a", "stock_b", "head_to_head_verdict"],
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS concall_qa_labels (
    concall_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    quarter_end TEXT NOT NULL,
    label TEXT NOT NULL,
    reason TEXT,
    quote TEXT,
    quote_found INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL,
    labeled_at TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    PRIMARY KEY (concall_id, seq)
);
CREATE TABLE IF NOT EXISTS concall_commitments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    concall_id INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    quarter_end TEXT NOT NULL,
    category TEXT,
    metric TEXT,
    target_text TEXT NOT NULL,
    target_value REAL,
    target_unit TEXT,
    target_period TEXT,
    direction TEXT,
    quote TEXT NOT NULL,
    quote_found INTEGER NOT NULL DEFAULT 1,
    model TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    UNIQUE (concall_id, quote, target_text)
);
CREATE TABLE IF NOT EXISTS concall_topic_stance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    concall_id INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    quarter_end TEXT NOT NULL,
    topic TEXT NOT NULL,
    stance TEXT NOT NULL,
    summary TEXT NOT NULL,
    quote TEXT,
    quote_found INTEGER NOT NULL DEFAULT 0,
    evidence_count INTEGER NOT NULL DEFAULT 1,
    model TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    UNIQUE (concall_id, topic)
);
CREATE TABLE IF NOT EXISTS concall_summary (
    concall_id INTEGER PRIMARY KEY,
    symbol TEXT NOT NULL,
    quarter_end TEXT NOT NULL,
    sentiment TEXT NOT NULL,
    summary TEXT NOT NULL,
    positives_json TEXT NOT NULL DEFAULT '[]',
    negatives_json TEXT NOT NULL DEFAULT '[]',
    risks_json TEXT NOT NULL DEFAULT '[]',
    quote TEXT,
    model TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    raw_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concall_ask_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    quarter_end TEXT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    found INTEGER NOT NULL,
    sources_json TEXT NOT NULL,
    model TEXT NOT NULL,
    asked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concall_comparisons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol_a TEXT NOT NULL,
    symbol_b TEXT NOT NULL,
    quarter_a TEXT,
    quarter_b TEXT,
    comparison_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    summary_markdown TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize(text: str | None) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = (
        text.replace("\ufb01", "fi").replace("\ufb02", "fl").replace("\ufb00", "ff")
        .replace("\ufb03", "ffi").replace("\ufb04", "ffl")
        .replace("\u2060", "").replace("\u200b", "").replace("\ufeff", "")
        .replace("\u00a0", " ")
    )
    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip(" \n\t\"'“”‘’")


def quote_found(quote: str | None, source: str | None) -> bool:
    """True when quote appears word for word in source (after normalization)."""
    q = _normalize(quote)
    if len(q) < 8:
        return False
    if q.startswith("...") or "..." in q or "…" in q:
        q = q.strip(".… ")
    return bool(q) and q in _normalize(source)


def _clean_topic(value: str | None) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", (value or "").lower()).strip("_")
    return text[:40] or "other"


def ensure_schema(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def _chat_json(system: str, user: str, schema: dict[str, Any],
               model: str = DEFAULT_MODEL, timeout: float = 900) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "format": schema,
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 6144, "stop": []},
    }
    try:
        response = requests.post(CHAT_URL, json=payload, timeout=timeout)
    except requests.ConnectionError as error:
        raise RuntimeError(
            f"Cannot reach Ollama at {LM_STUDIO_HOST}. Start it with "
            f"'brew services start ollama' or 'ollama serve'. ({error})"
        ) from error
    response.raise_for_status()
    content = response.json().get("message", {}).get("content", "")
    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Model did not return JSON: {content[:300]}") from error
    if not isinstance(result, dict):
        raise RuntimeError(f"Model returned JSON {type(result).__name__}, not an object")
    return result


def _call_filter(symbol: str | None, quarter: str | None, extra: str = "") -> tuple[str, list[Any]]:
    sql = (
        "SELECT t.id AS concall_id, t.symbol, t.quarter_end FROM concall_transcripts t "
        "WHERE t.fetch_status='ok' "
    )
    params: list[Any] = []
    if symbol:
        sql += "AND t.symbol=? "
        params.append(symbol.upper())
    if quarter:
        sql += "AND t.quarter_end=? "
        params.append(quarter)
    if extra:
        sql += extra
    sql += "ORDER BY t.symbol, t.quarter_end"
    return sql, params


def _qa_rows(db: sqlite3.Connection, symbol: str | None, quarter: str | None,
             redo: bool) -> list[sqlite3.Row]:
    params: list[Any] = []
    sql = (
        "SELECT t.id AS concall_id, t.symbol, t.quarter_end, q.seq, "
        "q.question_speaker, q.question_text, q.answer_speakers, q.answer_text "
        "FROM concall_transcripts t JOIN concall_qa q ON q.concall_id=t.id "
        "WHERE t.fetch_status='ok' "
    )
    if symbol:
        sql += "AND t.symbol=? "
        params.append(symbol.upper())
    if quarter:
        sql += "AND t.quarter_end=? "
        params.append(quarter)
    if not redo:
        sql += (
            "AND NOT EXISTS (SELECT 1 FROM concall_qa_labels l "
            "WHERE l.concall_id=q.concall_id AND l.seq=q.seq) "
        )
    sql += "ORDER BY t.symbol, t.quarter_end, q.seq"
    return db.execute(sql, params).fetchall()


def label_one(row: sqlite3.Row, model: str, max_question: int = 2000,
              max_answer: int = 6000) -> dict[str, Any]:
    question = (row["question_text"] or "")[:max_question]
    answer = (row["answer_text"] or "")[:max_answer]
    user = f"QUESTION:\n{question}\n\nANSWER:\n{answer}"
    result = _chat_json(QA_SYSTEM, user, QA_SCHEMA, model)
    label = str(result.get("label") or "").strip().lower()
    if label not in QA_LABELS:
        raise RuntimeError(f"Model returned an unknown label: {label!r}")
    model_quote = result.get("quote")
    if not isinstance(model_quote, str):
        model_quote = None
    found = quote_found(model_quote, answer)
    raw = {
        "model_label": label,
        "model_reason": result.get("reason"),
        "model_quote": model_quote,
        "quote_found": found,
        "answer_truncated": len(row["answer_text"] or "") > max_answer,
        "question_truncated": len(row["question_text"] or "") > max_question,
    }
    return {
        "concall_id": row["concall_id"],
        "seq": row["seq"],
        "symbol": row["symbol"],
        "quarter_end": row["quarter_end"],
        "label": label,
        "reason": str(result.get("reason") or "")[:500],
        "quote": model_quote if found else None,
        "quote_found": 1 if found else 0,
        "model": model,
        "labeled_at": _now_utc(),
        "raw_json": json.dumps(raw, ensure_ascii=False, separators=(",", ":")),
    }


def _save_qa(db: sqlite3.Connection, rows: list[dict[str, Any]]) -> int:
    columns = [
        "concall_id", "seq", "symbol", "quarter_end", "label", "reason",
        "quote", "quote_found", "model", "labeled_at", "raw_json",
    ]
    sql = (
        f"INSERT OR REPLACE INTO concall_qa_labels ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)})"
    )
    for row in rows:
        db.execute(sql, [row[name] for name in columns])
    db.commit()
    return len(rows)


def _qa_summary(rows: list[dict[str, Any]], failed: int) -> dict[str, Any]:
    counts = {label: 0 for label in QA_LABELS}
    quotes = 0
    for row in rows:
        counts[row["label"]] += 1
        quotes += row["quote_found"]
    return {"labeled": len(rows), "failed": failed, "counts": counts, "quote_found": quotes}


def cmd_qa(args: argparse.Namespace) -> int:
    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    rows = _qa_rows(db, args.symbol, args.quarter, args.redo)
    if args.limit:
        rows = rows[:args.limit]
    if not rows:
        print("No unlabeled Q&A pairs found. Use --redo to label again.")
        return 0
    print(f"Labeling {len(rows)} Q&A pairs with {args.model}")
    results: list[dict[str, Any]] = []
    failed = 0
    for index, row in enumerate(rows, 1):
        try:
            result = label_one(row, args.model)
        except Exception as error:  # noqa: BLE001 - one bad pair must not stop the run
            failed += 1
            print(f"  [{index}/{len(rows)}] FAILED {row['symbol']} {row['quarter_end']} "
                  f"seq {row['seq']}: {type(error).__name__}: {error}")
            continue
        results.append(result)
        if args.verbose or index <= 3 or index == len(rows):
            print(f"  [{index}/{len(rows)}] {row['symbol']} {row['quarter_end']} seq {row['seq']}: "
                  f"{result['label']} (quote_found={result['quote_found']})")
    summary = _qa_summary(results, failed)
    print("Summary:", json.dumps(summary))
    if args.apply:
        _save_qa(db, results)
        print(f"Wrote {len(results)} rows to concall_qa_labels")
    else:
        print("Dry run. Add --apply to write rows.")
        for item in results[:5]:
            print(" ", item["symbol"], item["quarter_end"], item["seq"], item["label"],
                  "|", item["reason"][:100])
    return 0


def _management_text(db: sqlite3.Connection, concall_id: int) -> str:
    rows = db.execute(
        """SELECT speaker, text FROM concall_segments
           WHERE concall_id=? AND role='management' AND section IN ('earnings','main')
           ORDER BY seq""",
        (concall_id,),
    ).fetchall()
    return "\n".join(f"{row['speaker']}: {row['text']}" for row in rows)


def _chunk_text(text: str, size: int = 5000, overlap: int = 400) -> list[str]:
    if len(text) <= size:
        return [text] if text.strip() else []
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            # Prefer to end on a sentence or line break near the limit.
            cut = max(text.rfind(". ", start + size // 2, end),
                      text.rfind("\n", start + size // 2, end))
            if cut > start:
                end = cut + 1
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [chunk for chunk in chunks if chunk.strip()]


def extract_call(db: sqlite3.Connection, concall_id: int, symbol: str,
                 quarter_end: str, model: str, chunk_size: int = 5000) -> dict[str, Any]:
    text = _management_text(db, concall_id)
    if not text.strip():
        return {"status": "no_text", "commitments": [], "topics": [], "summary": None}
    chunks = _chunk_text(text, chunk_size)
    commitments: list[dict[str, Any]] = []
    seen_quotes: set[str] = set()
    dropped_quotes = 0
    topic_evidence: dict[str, list[dict[str, Any]]] = {}
    risks: list[str] = []
    seen_risks: set[str] = set()
    chunk_summaries: list[str] = []
    chunk_errors: list[str] = []
    for index, chunk in enumerate(chunks, 1):
        user = f"TRANSCRIPT EXCERPT (part {index} of {len(chunks)}):\n{chunk}"
        try:
            result = _chat_json(EXTRACT_SYSTEM, user, EXTRACT_SCHEMA, model)
        except Exception as error:  # noqa: BLE001 - keep going on one bad chunk
            chunk_errors.append(f"chunk {index}: {type(error).__name__}: {error}")
            continue
        for item in result.get("commitments") or []:
            if not isinstance(item, dict):
                continue
            quote = str(item.get("quote") or "").strip()
            target = str(item.get("target_text") or "").strip()
            if not quote or not target:
                continue
            found = quote_found(quote, chunk)
            if not found:
                dropped_quotes += 1
                continue
            key = _normalize(quote)
            if key in seen_quotes:
                continue
            seen_quotes.add(key)
            direction = str(item.get("direction") or "none").lower()
            category = str(item.get("category") or "other").lower()
            value = item.get("value")
            try:
                number = float(value) if value is not None else None
            except (TypeError, ValueError):
                number = None
            commitments.append({
                "concall_id": concall_id,
                "symbol": symbol,
                "quarter_end": quarter_end,
                "category": category if category in CATEGORIES else "other",
                "metric": str(item.get("metric") or "")[:120],
                "target_text": target[:500],
                "target_value": number,
                "target_unit": str(item.get("unit") or "")[:40] or None,
                "target_period": str(item.get("target_period") or "")[:60] or None,
                "direction": direction if direction in DIRECTIONS else "none",
                "quote": quote[:800],
                "model": model,
                "extracted_at": _now_utc(),
                "raw_json": json.dumps({"chunk": index, "item": item},
                                       ensure_ascii=False, separators=(",", ":")),
            })
        chunk_summary = str(result.get("chunk_summary") or "").strip()
        if chunk_summary:
            chunk_summaries.append(chunk_summary)
        for risk in result.get("risks") or []:
            text_risk = str(risk).strip()
            if len(text_risk) < 15 or PLACEHOLDER_RISK_RX.match(text_risk):
                continue
            key = _normalize(text_risk)
            if key not in seen_risks:
                seen_risks.add(key)
                risks.append(text_risk[:200])
        for item in result.get("topics") or []:
            if not isinstance(item, dict):
                continue
            topic = _clean_topic(str(item.get("topic") or ""))
            stance = str(item.get("stance") or "").lower()
            summary = str(item.get("summary") or "").strip()
            if stance not in STANCES or not summary:
                continue
            quote = item.get("quote")
            quote_text = quote.strip() if isinstance(quote, str) else None
            found = quote_found(quote_text, chunk) if quote_text else False
            topic_evidence.setdefault(topic, []).append({
                "stance": stance,
                "summary": summary[:300],
                "quote": quote_text[:500] if found else None,
                "model_quote": quote_text[:500] if quote_text else None,
                "quote_found": found,
                "chunk": index,
            })
        print(f"  chunk {index}/{len(chunks)}: commitments={len(result.get('commitments') or [])} "
              f"topics={len(result.get('topics') or [])}", flush=True)

    topics: list[dict[str, Any]] = []
    for topic, items in topic_evidence.items():
        votes = {stance: 0 for stance in STANCES}
        for item in items:
            votes[item["stance"]] += 1
        best = max(STANCES, key=lambda stance: votes[stance])
        if list(votes.values()).count(max(votes.values())) > 1:
            best = "neutral"
        summaries: list[str] = []
        quote = None
        for item in items:
            if item["summary"] not in summaries:
                summaries.append(item["summary"])
            if quote is None and item["quote"]:
                quote = item["quote"]
        topics.append({
            "concall_id": concall_id,
            "symbol": symbol,
            "quarter_end": quarter_end,
            "topic": topic,
            "stance": best,
            "summary": " | ".join(summaries[:3])[:700],
            "quote": quote,
            "quote_found": 1 if quote else 0,
            "evidence_count": len(items),
            "model": model,
            "extracted_at": _now_utc(),
            "raw_json": json.dumps({"votes": votes, "items": items},
                                   ensure_ascii=False, separators=(",", ":")),
        })

    summary = _build_summary(db, concall_id, symbol, quarter_end, model,
                             commitments, topics, chunk_summaries=chunk_summaries,
                             risks=risks)
    return {
        "status": "ok",
        "chunks": len(chunks),
        "chunk_errors": chunk_errors,
        "commitments": commitments,
        "topics": topics,
        "risks": risks,
        "dropped_quotes": dropped_quotes,
        "summary": summary,
    }


META_PREFIX_RX = re.compile(
    r"^(?:the\s+)?(?:transcript\s+)?excerpt[^.]{0,60}?[.:]\s*", re.I
)
PLACEHOLDER_RISK_RX = re.compile(
    r"^(?:none|nil|n/?a\b|not?\b|nothing\b|no\s+(?:major|significant|material|specific)?\s*"
    r"(?:risk|concern)\w*|no\s+risk\w*\s+mentioned)", re.I
)


def _clean_sentences(text: str) -> list[str]:
    """Split one chunk summary into sentences and drop model meta talk."""
    text = META_PREFIX_RX.sub("", (text or "").strip())
    out: list[str] = []
    for part in re.split(r"(?<=[.!?])\s+", text):
        part = part.strip()
        # Chunk overlap leaves short fragments; they are not real sentences.
        if len(part) < 25:
            continue
        out.append(part)
    return out


def _dedupe_sentences(chunk_summaries: list[str]) -> list[str]:
    """Remove repeated sentences caused by the chunk overlap."""
    seen: set[str] = set()
    out: list[str] = []
    for chunk_summary in chunk_summaries:
        for sentence in _clean_sentences(chunk_summary):
            key = " ".join(re.sub(r"[^a-z0-9 ]", " ", sentence.lower()).split())
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(sentence)
    return out


def _stance_weight(topics: list[dict[str, Any]], stance: str) -> int:
    return sum(int(item.get("evidence_count") or 1)
               for item in topics if item.get("stance") == stance)


def _guidance_lines(commitments: list[dict[str, Any]], limit: int = 8) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    for item in commitments:
        metric = (item.get("metric") or "").strip()
        target = (item.get("target_text") or "").strip()
        period = (item.get("target_period") or "").strip()
        if not target:
            continue
        line = f"- {metric}: {target}" if metric else f"- {target}"
        if period:
            line += f" ({period})"
        key = _normalize(line)
        if key in seen:
            continue
        seen.add(key)
        lines.append(line[:300])
        if len(lines) >= limit:
            break
    return lines


def _build_summary(db: sqlite3.Connection, concall_id: int, symbol: str,
                   quarter_end: str, model: str,
                   commitments: list[dict[str, Any]],
                   topics: list[dict[str, Any]],
                   chunk_summaries: list[str] | None = None,
                   risks: list[str] | None = None) -> dict[str, Any] | None:
    counts = db.execute(
        """SELECT label, COUNT(*) AS n FROM concall_qa_labels
           WHERE concall_id=? GROUP BY label""",
        (concall_id,),
    ).fetchall()
    qa_counts = {row["label"]: row["n"] for row in counts}
    chunk_summaries = chunk_summaries or []
    risks = [item for item in (risks or []) if item]
    if not commitments and not topics and not qa_counts and not chunk_summaries:
        return None
    # Sentiment from topic stance, weighted by how often each topic was seen.
    positive = _stance_weight(topics, "positive")
    negative = _stance_weight(topics, "negative")
    if positive == 0 and negative == 0:
        sentiment = "neutral"
    elif negative >= positive * 1.25:
        sentiment = "negative"
    elif positive >= negative * 1.25:
        sentiment = "positive"
    else:
        sentiment = "neutral"

    sentences = _dedupe_sentences(chunk_summaries)
    if not sentences:
        sentences = [item["summary"] for item in topics if item.get("summary")]

    blocks: list[str] = [f"{symbol} earnings call for the quarter ending {quarter_end}."]
    tone = f"Tone: {sentiment}."
    if qa_counts:
        answered = qa_counts.get("answered", 0)
        partial = qa_counts.get("partial", 0)
        missed = qa_counts.get("not_answered", 0)
        tone += (f" Q&A labels: {answered} answered, {partial} partial, "
                 f"{missed} not answered.")
    blocks.append(tone)

    if sentences:
        body = "\n".join(f"- {sentence}" for sentence in sentences[:25])
        blocks.append("What management said:\n" + body)

    guidance = _guidance_lines(commitments)
    if guidance:
        blocks.append("Guidance and targets:\n" + "\n".join(guidance))

    if topics:
        topic_line = "; ".join(
            f"{item['topic']} ({item['stance']})" for item in topics[:10]
        )
        blocks.append("Topics: " + topic_line + ".")

    if risks:
        blocks.append("Risks:\n" + "\n".join(f"- {risk}" for risk in risks[:8]))

    summary = "\n\n".join(blocks)[:12000]

    positives = [item["summary"] for item in topics if item.get("stance") == "positive"]
    negatives = [item["summary"] for item in topics if item.get("stance") == "negative"]
    if not risks:
        risks = negatives[:8]
    quote = None
    for item in commitments:
        if item.get("quote"):
            quote = item["quote"]
            break
    if quote is None:
        for item in topics:
            if item.get("quote"):
                quote = item["quote"]
                break
    evidence_text = " ".join(
        [item["quote"] or "" for item in commitments]
        + [item["quote"] or "" for item in topics]
    )
    found = quote_found(quote, evidence_text) if quote else False
    return {
        "concall_id": concall_id,
        "symbol": symbol,
        "quarter_end": quarter_end,
        "sentiment": sentiment,
        "summary": summary,
        "positives_json": json.dumps(positives[:12], ensure_ascii=False),
        "negatives_json": json.dumps(negatives[:12], ensure_ascii=False),
        "risks_json": json.dumps(risks[:12], ensure_ascii=False),
        "quote": quote if found else None,
        "model": model,
        "generated_at": _now_utc(),
        "raw_json": json.dumps({"chunk_summaries": chunk_summaries,
                                "risks": risks,
                                "qa_counts": qa_counts},
                               ensure_ascii=False, separators=(",", ":")),
    }


def _save_extract(db: sqlite3.Connection, concall_id: int,
                  extracted: dict[str, Any]) -> dict[str, int]:
    db.execute("DELETE FROM concall_commitments WHERE concall_id=?", (concall_id,))
    db.execute("DELETE FROM concall_topic_stance WHERE concall_id=?", (concall_id,))
    commitment_cols = [
        "concall_id", "symbol", "quarter_end", "category", "metric", "target_text",
        "target_value", "target_unit", "target_period", "direction", "quote",
        "model", "extracted_at", "raw_json",
    ]
    for item in extracted["commitments"]:
        db.execute(
            f"INSERT OR IGNORE INTO concall_commitments ({', '.join(commitment_cols)}) "
            f"VALUES ({', '.join('?' for _ in commitment_cols)})",
            [item[name] for name in commitment_cols],
        )
    topic_cols = [
        "concall_id", "symbol", "quarter_end", "topic", "stance", "summary",
        "quote", "quote_found", "evidence_count", "model", "extracted_at", "raw_json",
    ]
    for item in extracted["topics"]:
        db.execute(
            f"INSERT OR REPLACE INTO concall_topic_stance ({', '.join(topic_cols)}) "
            f"VALUES ({', '.join('?' for _ in topic_cols)})",
            [item[name] for name in topic_cols],
        )
    summary = extracted.get("summary")
    if summary:
        cols = [
            "concall_id", "symbol", "quarter_end", "sentiment", "summary",
            "positives_json", "negatives_json", "risks_json", "quote", "model",
            "generated_at", "raw_json",
        ]
        db.execute(
            f"INSERT OR REPLACE INTO concall_summary ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' for _ in cols)})",
            [summary[name] for name in cols],
        )
    db.commit()
    return {
        "commitments": len(extracted["commitments"]),
        "topics": len(extracted["topics"]),
        "summary": 1 if summary else 0,
    }


COMPARE_TOPICS = (
    "growth", "demand", "capex", "margin", "order_book", "guidance",
    "pricing", "capacity",
)
DOSSIER_MAX_QA = 6
DOSSIER_MAX_COMMITMENTS = 25
DOSSIER_MAX_TOPICS = 8


def _clip(text: str | None, size: int) -> str:
    """Cut text to size characters and mark the cut."""
    value = (text or "").strip()
    if len(value) <= size:
        return value
    return value[:size].rstrip() + "..."


def _json_items(value: str | None, limit: int) -> list[str]:
    """Read a JSON list column and keep the first limit items as text."""
    try:
        items = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []
    return [str(item) for item in items[:limit]]


def _summary_quarter(db: sqlite3.Connection, symbol: str,
                     quarter_end: str | None) -> sqlite3.Row | None:
    """Return the concall_summary row for a symbol, or the latest one."""
    sql = "SELECT * FROM concall_summary WHERE symbol = ?"
    params: list[Any] = [symbol]
    if quarter_end:
        sql += " AND quarter_end = ?"
        params.append(quarter_end)
    sql += " ORDER BY quarter_end DESC LIMIT 1"
    return db.execute(sql, params).fetchone()


def _build_stock_dossier(db: sqlite3.Connection, symbol: str,
                        quarter_end: str | None = None,
                        history_quarters: int = 4) -> dict[str, Any]:
    """Build one compact evidence bundle for a symbol.

    Reads only saved rows: summary, commitments, Q&A labels, and topic stance.
    No transcript text goes in, so the result stays small enough for a local
    model with a 16k context.
    """
    db.row_factory = sqlite3.Row
    symbol = symbol.upper()
    dossier: dict[str, Any] = {"symbol": symbol, "quarter_end": None,
                               "overview": None, "commitments": [],
                               "qa": None, "stance": [], "notes": []}
    summary = _summary_quarter(db, symbol, quarter_end)
    if summary is None:
        dossier["notes"].append(
            f"no concall_summary row for {symbol}"
            + (f" in {quarter_end}" if quarter_end else "")
        )
        return dossier
    target = summary["quarter_end"]
    dossier["quarter_end"] = target
    dossier["overview"] = {
        "quarter_end": target,
        "sentiment": summary["sentiment"],
        "summary": _clip(summary["summary"], 550),
        "positives": _json_items(summary["positives_json"], 4),
        "negatives": _json_items(summary["negatives_json"], 4),
        "risks": _json_items(summary["risks_json"], 4),
    }

    # Historical commitments, oldest first, limited to the last N quarters.
    rows = db.execute(
        """SELECT quarter_end, category, metric, target_text, target_value,
                  target_unit, target_period, direction, quote, quote_found
           FROM concall_commitments WHERE symbol = ?
           ORDER BY quarter_end ASC, id ASC""",
        (symbol,),
    ).fetchall()
    quarters = sorted({row["quarter_end"] for row in rows})
    keep = set(quarters[-history_quarters:]) if history_quarters > 0 else set(quarters)
    commitments: list[dict[str, Any]] = []
    for row in rows:
        if row["quarter_end"] not in keep:
            continue
        commitments.append({
            "quarter_end": row["quarter_end"],
            "category": row["category"],
            "metric": row["metric"],
            "target_text": _clip(row["target_text"], 300),
            "target_value": row["target_value"],
            "target_unit": row["target_unit"],
            "target_period": row["target_period"],
            "direction": row["direction"],
            "quote": _clip(row["quote"], 220),
            "quote_found": bool(row["quote_found"]),
        })
    dossier["commitments"] = commitments[-DOSSIER_MAX_COMMITMENTS:]
    dossier["commitment_quarters"] = [q for q in quarters if q in keep]
    if len(dossier["commitment_quarters"]) < 2:
        dossier["notes"].append(
            "commitments cover only one quarter, so delivery cannot be tested"
        )
    if not commitments:
        dossier["notes"].append("no concall_commitments rows")

    # Tough questions in the target quarter.
    counts = {label: 0 for label in QA_LABELS}
    for row in db.execute(
        """SELECT label, COUNT(*) AS n FROM concall_qa_labels
           WHERE symbol = ? AND quarter_end = ? GROUP BY label""",
        (symbol, target),
    ):
        if row["label"] in counts:
            counts[row["label"]] = row["n"]
    tough = [
        {
            "seq": row["seq"],
            "question_speaker": row["question_speaker"],
            "question_firm": row["question_firm"],
            "question_text": _clip(row["question_text"], 400),
            "answer_text": _clip(row["answer_text"], 700),
            "label": row["label"],
            "reason": _clip(row["reason"], 200),
        }
        for row in db.execute(
            """SELECT q.seq, q.question_speaker, q.question_firm, q.question_text,
                      q.answer_text, l.label, l.reason
               FROM concall_qa q
               JOIN concall_qa_labels l
                 ON l.concall_id = q.concall_id AND l.seq = q.seq
               WHERE q.concall_id = ? AND l.label IN ('partial', 'not_answered')
               ORDER BY q.seq LIMIT ?""",
            (summary["concall_id"], DOSSIER_MAX_QA),
        )
    ]
    total_qa = sum(counts.values())
    dossier["qa"] = {
        "answered": counts["answered"],
        "partial": counts["partial"],
        "not_answered": counts["not_answered"],
        "total_labelled": total_qa,
        "tough": tough,
    }
    if not total_qa:
        dossier["notes"].append(
            "no Q&A labels for this quarter, so pushback handling cannot be read"
        )

    # Growth, demand, capex and margin stance for the target quarter.
    stance_rows = db.execute(
        """SELECT topic, stance, summary, quote FROM concall_topic_stance
           WHERE symbol = ? AND quarter_end = ?
           ORDER BY evidence_count DESC, topic ASC""",
        (symbol, target),
    ).fetchall()
    preferred = [row for row in stance_rows if row["topic"] in COMPARE_TOPICS]
    others = [row for row in stance_rows if row["topic"] not in COMPARE_TOPICS]
    for row in (preferred + others)[:DOSSIER_MAX_TOPICS]:
        dossier["stance"].append({
            "topic": row["topic"],
            "stance": row["stance"],
            "summary": _clip(row["summary"], 220),
            "quote": _clip(row["quote"], 180),
        })
    if not dossier["stance"]:
        dossier["notes"].append("no concall_topic_stance rows for this quarter")
    return dossier


def _dossier_tokens(dossier: dict[str, Any]) -> int:
    """Rough token count of a dossier (about four characters per token)."""
    return len(json.dumps(dossier, ensure_ascii=False)) // 4


def cmd_dossier(args: argparse.Namespace) -> int:
    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    for symbol in args.symbols:
        dossier = _build_stock_dossier(db, symbol, args.quarter, args.quarters)
        print(f"== {symbol.upper()} ({_dossier_tokens(dossier)} tokens)")
        if dossier["notes"]:
            for note in dossier["notes"]:
                print(f"  note: {note}")
        print(json.dumps(dossier, indent=2, ensure_ascii=False))
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    sql, params = _call_filter(args.symbol, args.quarter)
    calls = db.execute(sql, params).fetchall()
    if args.limit:
        calls = calls[:args.limit]
    if not calls:
        print("No concall transcripts found for that filter.")
        return 0
    print(f"Extracting commitments, topics, and summary for {len(calls)} call(s) with {args.model}")
    total = {"calls": 0, "chunks": 0, "commitments": 0, "topics": 0, "summaries": 0,
             "errors": 0}
    for call in calls:
        print(f"== {call['symbol']} {call['quarter_end']} (concall_id={call['concall_id']})")
        extracted = extract_call(db, call["concall_id"], call["symbol"],
                                 call["quarter_end"], args.model, args.chunk_size)
        if extracted["status"] != "ok":
            print("  no management text; skipped")
            total["errors"] += 1
            continue
        for error in extracted.get("chunk_errors", []):
            print(f"  chunk error: {error}")
        total["errors"] += len(extracted.get("chunk_errors", []))
        total["calls"] += 1
        total["chunks"] += extracted.get("chunks", 0)
        if args.apply and extracted["chunks"]:
            saved = _save_extract(db, call["concall_id"], extracted)
            total["commitments"] += saved["commitments"]
            total["topics"] += saved["topics"]
            total["summaries"] += saved["summary"]
            print(f"  saved: {saved}, dropped quotes: {extracted.get('dropped_quotes', 0)}")
        else:
            total["commitments"] += len(extracted["commitments"])
            total["topics"] += len(extracted["topics"])
            total["summaries"] += 1 if extracted.get("summary") else 0
    print("Totals:", json.dumps(total))
    if not args.apply:
        print("Dry run. Add --apply to write rows.")
    return 0


SYNONYMS = {
    "improve": ("higher", "increase", "inch", "expand", "grow", "better"),
    "improvement": ("higher", "increase", "inch", "expand", "grow", "better"),
    "increase": ("higher", "grow", "inch"),
    "decrease": ("lower", "cut", "reduce"),
    "margin": ("ebitda", "profitability"),
    "revenue": ("sales", "income"),
    "hire": ("hiring", "headcount", "recruit"),
    "hiring": ("hire", "headcount", "recruit"),
    "capex": ("capital expenditure",),
    "dividend": ("payout", "buyback"),
}


def _tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if len(word) > 2 and word not in STOP_WORDS:
            tokens.append(word)
    return tokens


def _hits(hay: str, token: str) -> int:
    words = [token, *SYNONYMS.get(token, ())]
    return sum(1 for word in words if word in hay)


def _ask_candidates(db: sqlite3.Connection, symbol: str, quarter: str | None,
                    question: str, top: int, context_chars: int) -> list[dict[str, Any]]:
    """Find the Q&A pairs and management turns that best match the question."""
    tokens = _tokens(question)
    if not tokens:
        tokens = [word for word in re.findall(r"[a-z0-9]+", question.lower()) if len(word) > 1]
    candidates: list[dict[str, Any]] = []

    sql = (
        "SELECT q.seq, q.question_text, q.answer_text, t.quarter_end, t.source_url "
        "FROM concall_qa q JOIN concall_transcripts t ON t.id=q.concall_id "
        "WHERE t.symbol=? AND t.fetch_status='ok' "
    )
    params: list[Any] = [symbol.upper()]
    if quarter:
        sql += "AND t.quarter_end=? "
        params.append(quarter)
    for row in db.execute(sql, params):
        qtext = row["question_text"] or ""
        atext = row["answer_text"] or ""
        answer_hay = _normalize(atext)
        question_hay = _normalize(qtext)
        distinct = list(dict.fromkeys(tokens))
        score = 3 * sum(1 for token in distinct if _hits(question_hay, token))
        score += 2 * sum(1 for token in distinct if _hits(answer_hay, token))
        score += sum(min(answer_hay.count(token), 2) for token in distinct)
        if score <= 0:
            continue
        excerpt = (f"[QA {row['seq']}] ({row['quarter_end']}) Analyst: {qtext[:600]}\n"
                   f"Management: {atext[:1800]}")
        candidates.append({
            "kind": "qa", "seq": row["seq"], "quarter_end": row["quarter_end"],
            "source_url": row["source_url"],
            "label": f"QA {row['seq']}", "score": score, "excerpt": excerpt,
        })

    sql = (
        "SELECT s.seq, s.speaker, s.text, t.quarter_end, t.source_url "
        "FROM concall_segments s JOIN concall_transcripts t ON t.id=s.concall_id "
        "WHERE t.symbol=? AND t.fetch_status='ok' "
        "AND s.role='management' AND s.section IN ('earnings','main') "
    )
    params = [symbol.upper()]
    if quarter:
        sql += "AND t.quarter_end=? "
        params.append(quarter)
    for row in db.execute(sql, params):
        text = row["text"] or ""
        hay = _normalize(text)
        distinct = list(dict.fromkeys(tokens))
        score = 2 * sum(1 for token in distinct if _hits(hay, token))
        score += sum(min(hay.count(token), 2) for token in distinct)
        if score <= 0:
            continue
        excerpt = (f"[TURN {row['seq']}] ({row['quarter_end']}) {row['speaker']}: "
                   f"{text[:1800]}")
        candidates.append({
            "kind": "turn", "seq": row["seq"], "quarter_end": row["quarter_end"],
            "source_url": row["source_url"],
            "label": f"TURN {row['seq']}", "score": score, "excerpt": excerpt,
        })

    candidates.sort(key=lambda item: (-item["score"], item["quarter_end"],
                                      item["kind"], item["seq"]))
    chosen: list[dict[str, Any]] = []
    used = 0
    for item in candidates:
        length = len(item["excerpt"]) + 2
        if chosen and used + length > context_chars:
            break
        chosen.append(item)
        used += length
        if len(chosen) >= top:
            break
    return chosen


def ask_question(symbol: str, question: str, quarter: str | None = None,
                database: Any = DEFAULT_DATABASE, model: str = DEFAULT_MODEL,
                top: int = 8, context_chars: int = 12000,
                ollama_host: str = LM_STUDIO_HOST) -> dict[str, Any]:
    """Ask one question about one concall transcript. Return a result dict."""
    db = sqlite3.connect(str(database), timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    symbol = symbol.upper()
    question = question.strip()
    result: dict[str, Any] = {
        "symbol": symbol, "quarter": quarter, "question": question,
        "answer": "", "found": False, "sources": [], "candidates": [],
        "error": None,
    }
    check = "SELECT 1 FROM concall_transcripts WHERE symbol=? AND fetch_status='ok' "
    params: list[Any] = [symbol]
    if quarter:
        check += "AND quarter_end=? "
        params.append(quarter)
    if not db.execute(check + "LIMIT 1", params).fetchone():
        result["error"] = (
            f"No concall transcript found for {symbol}"
            + (f" {quarter}" if quarter else "")
        )
        db.close()
        return result
    chosen = _ask_candidates(db, symbol, quarter, question, top, context_chars)
    if not chosen:
        result["answer"] = "No matching part found in the call for that question."
        db.close()
        return result
    context = "\n\n".join(item["excerpt"] for item in chosen)
    user = f"QUESTION:\n{question}\n\nEXCERPTS:\n{context}"
    model_result = _chat_json(ASK_SYSTEM, user, ASK_SCHEMA, model)
    answer = str(model_result.get("answer") or "").strip() or "Not found in the call."
    found = bool(model_result.get("found", True)) and "not found in the call" not in answer.lower()
    by_label = {item["label"].upper(): item for item in chosen}
    sources: list[dict[str, Any]] = []
    for item in model_result.get("sources") or []:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source") or "").strip().strip("[]").upper()
        source = re.sub(r"\s+", " ", source)
        quote = str(item.get("quote") or "").strip()
        match = by_label.get(source)
        verified = bool(match) and quote_found(quote, match["excerpt"])
        sources.append({
            "source": source or None,
            "symbol": symbol,
            "kind": match["kind"] if match else None,
            "seq": match["seq"] if match else None,
            "quarter_end": match["quarter_end"] if match else None,
            "source_url": match["source_url"] if match else None,
            "quote": quote if verified else None,
            "model_quote": quote or None,
            "quote_found": verified,
            "source_in_context": bool(match),
        })
    result.update({
        "answer": answer, "found": found, "sources": sources,
        "candidates": [item["label"] for item in chosen],
    })
    db.execute(
        """INSERT INTO concall_ask_log (symbol, quarter_end, question, answer, found,
               sources_json, model, asked_at) VALUES (?,?,?,?,?,?,?,?)""",
        (symbol, quarter, question, answer, 1 if found else 0,
         json.dumps({"sources": sources,
                     "candidates": [item["label"] for item in chosen]},
                    ensure_ascii=False, separators=(",", ":")),
         model, _now_utc()),
    )
    db.commit()
    db.close()
    return result


def cmd_ask(args: argparse.Namespace) -> int:
    try:
        result = ask_question(
            args.symbol, args.question, args.quarter,
            database=args.database, model=args.model,
            top=args.top, context_chars=args.context_chars,
        )
    except Exception as error:  # noqa: BLE001 - report to user
        print(f"Error: {error}")
        return 1
    if result.get("error"):
        print(result["error"])
        return 1
    print(f"Q: {result['question']}")
    print(f"A: {result['answer']}")
    if not result["found"]:
        print("   (The model did not find the answer in the matched parts.)")
    for item in result["sources"]:
        if item["quote_found"]:
            tag = item["source"]
            quarter = f" {item['quarter_end']}" if item["quarter_end"] else ""
            print(f"   [{tag}{quarter}] \"{item['quote']}\"")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    symbol = args.symbol.upper()
    print("Q&A labels:")
    for row in db.execute(
        """SELECT quarter_end, label, COUNT(*) AS n FROM concall_qa_labels
           WHERE symbol=? GROUP BY quarter_end, label ORDER BY quarter_end, label""",
        (symbol,),
    ):
        print(f"  {row['quarter_end']} {row['label']}: {row['n']}")
    print("Commitments:")
    for row in db.execute(
        """SELECT quarter_end, category, metric, target_text, target_period
           FROM concall_commitments WHERE symbol=? ORDER BY quarter_end DESC, id LIMIT ?""",
        (symbol, args.limit),
    ):
        print(f"  {row['quarter_end']} [{row['category']}] {row['metric']}: "
              f"{row['target_text']} ({row['target_period']})")
    print("Topic stance:")
    for row in db.execute(
        """SELECT quarter_end, topic, stance, summary FROM concall_topic_stance
           WHERE symbol=? ORDER BY quarter_end DESC, topic LIMIT ?""",
        (symbol, args.limit),
    ):
        print(f"  {row['quarter_end']} {row['topic']} = {row['stance']}: {row['summary'][:100]}")
    print("Summary:")
    for row in db.execute(
        """SELECT quarter_end, sentiment, summary FROM concall_summary
           WHERE symbol=? ORDER BY quarter_end DESC LIMIT ?""",
        (symbol, args.limit),
    ):
        print(f"  {row['quarter_end']} {row['sentiment']}: {row['summary'][:160]}")
    return 0


def _qa_stats(dossier: dict[str, Any]) -> str:
    qa = dossier.get("qa") or {}
    return (f"{qa.get('answered', 0)} answered, {qa.get('partial', 0)} partial, "
            f"{qa.get('not_answered', 0)} not_answered, "
            f"{qa.get('total_labelled', 0)} labelled")


def _facts_line(dossier: dict[str, Any]) -> str:
    quarters = dossier.get("commitment_quarters") or []
    return (f"- {dossier.get('symbol')}: quarter {dossier.get('quarter_end')}, "
            f"QA labels: {_qa_stats(dossier)}, "
            f"commitment quarters: {len(quarters)} ({', '.join(quarters) or 'none'})")


def _compare_payload(dossier_a: dict[str, Any],
                     dossier_b: dict[str, Any]) -> str:
    facts = ("FACTS - copy these numbers exactly, do not change them:\n"
             + _facts_line(dossier_a) + "\n" + _facts_line(dossier_b) + "\n\n")
    return (facts
            + f"STOCK A DOSSIER ({dossier_a.get('symbol', 'A')}):\n"
            + json.dumps(dossier_a, ensure_ascii=False)
            + f"\n\nSTOCK B DOSSIER ({dossier_b.get('symbol', 'B')}):\n"
            + json.dumps(dossier_b, ensure_ascii=False))


def _qa_rating(qa: dict[str, Any]) -> str:
    """Rate Q&A handling from the label counts, not from the model."""
    total = int(qa.get("total_labelled", 0) or 0)
    if total == 0:
        return "insufficient_data"
    share = int(qa.get("answered", 0) or 0) / total
    if share >= 0.7:
        return "transparent"
    if share >= 0.4:
        return "mixed"
    return "evasive"


def _apply_qa_stats(result: dict[str, Any], dossiers: list[dict[str, Any]]) -> None:
    """Write the Q&A counts and rating from the dossier, not from the model."""
    for key, dossier in (("stock_a", dossiers[0]), ("stock_b", dossiers[1])):
        stock = result.get(key)
        if not isinstance(stock, dict):
            continue
        handling = stock.get("tough_questions_handling")
        if not isinstance(handling, dict):
            continue
        qa = dossier.get("qa") or {}
        handling["qa_stats"] = _qa_stats(dossier)
        handling["rating"] = _qa_rating(qa)
        evidence = str(handling.get("evidence") or "")
        weak = ("no q&a labels", "cannot be read", "no q&a")
        if int(qa.get("total_labelled", 0) or 0) == 0:
            handling["evidence"] = (
                "No Q&A labels are saved for this quarter, so management "
                "handling of tough questions cannot be read."
            )
        elif any(phrase in evidence.lower() for phrase in weak):
            handling["evidence"] = (
                f"{qa.get('answered', 0)} of {qa.get('total_labelled', 0)} analyst "
                f"questions were answered in full, {qa.get('partial', 0)} got a "
                f"partial answer, and {qa.get('not_answered', 0)} were not "
                "answered. The saved partial samples show where management gave "
                "less than a full answer."
            )


def _verdict_problems(result: dict[str, Any], symbol_a: str,
                      symbol_b: str) -> list[str]:
    """Find verdict fields that are too thin or name no stock."""
    verdict = result.get("head_to_head_verdict") or {}
    problems: list[str] = []
    for field in ("stronger_execution_trust", "better_qa_transparency",
                  "stronger_growth_conviction", "overall_takeaway"):
        text = str(verdict.get(field) or "").strip()
        if len(text.split()) < 8:
            problems.append(f"{field} is too short (2 to 4 sentences needed)")
            continue
        if symbol_a not in text.upper() and symbol_b not in text.upper():
            problems.append(f"{field} does not name {symbol_a} or {symbol_b}")
    return problems


def _compare_markdown(result: dict[str, Any], symbol_a: str, symbol_b: str,
                      model: str, quarter_a: str | None,
                      quarter_b: str | None) -> str:
    lines = [f"# Concall comparison: {symbol_a} vs {symbol_b}", "",
             f"- {symbol_a}: quarter {quarter_a or 'n/a'}",
             f"- {symbol_b}: quarter {quarter_b or 'n/a'}",
             f"- Model: {model}", ""]
    for key, symbol in (("stock_a", symbol_a), ("stock_b", symbol_b)):
        stock = result.get(key) or {}
        lines.append(f"## {symbol}")
        lines.append(str(stock.get("executive_summary", "")))
        lines.append("")
        lines.append("**Pros**")
        for item in stock.get("pros") or []:
            lines.append(f"- {item}")
        lines.append("")
        lines.append("**Cons**")
        for item in stock.get("cons") or []:
            lines.append(f"- {item}")
        lines.append("")
        trust = stock.get("execution_and_trust") or {}
        lines.append(f"**Execution and trust: {trust.get('rating', 'n/a')}**")
        lines.append(str(trust.get("evidence", "")))
        lines.append("")
        tough = stock.get("tough_questions_handling") or {}
        lines.append(f"**Tough questions: {tough.get('rating', 'n/a')}** "
                     f"({tough.get('qa_stats', 'no counts')})")
        lines.append(str(tough.get("evidence", "")))
        lines.append("")
        growth = stock.get("growth_confidence") or {}
        lines.append(f"**Growth confidence: {growth.get('rating', 'n/a')}**")
        lines.append(str(growth.get("evidence", "")))
        lines.append("")
    verdict = result.get("head_to_head_verdict") or {}
    lines.append("## Head to head")
    lines.append("**Stronger execution and trust:** "
                 + str(verdict.get("stronger_execution_trust", "")))
    lines.append("")
    lines.append("**Better Q&A transparency:** "
                 + str(verdict.get("better_qa_transparency", "")))
    lines.append("")
    lines.append("**Stronger growth conviction:** "
                 + str(verdict.get("stronger_growth_conviction", "")))
    lines.append("")
    lines.append("**Overall takeaway:** " + str(verdict.get("overall_takeaway", "")))
    lines.append("")
    return "\n".join(lines)


def _print_compare(result: dict[str, Any], symbol_a: str,
                   symbol_b: str) -> None:
    for key, symbol in (("stock_a", symbol_a), ("stock_b", symbol_b)):
        stock = result.get(key) or {}
        print(f"\n==== {symbol} ====")
        print(f"Summary: {stock.get('executive_summary', '-')}")
        print("Pros:")
        for item in stock.get("pros") or []:
            print(f"  + {item}")
        print("Cons:")
        for item in stock.get("cons") or []:
            print(f"  - {item}")
        trust = stock.get("execution_and_trust") or {}
        print(f"Execution and trust [{trust.get('rating', 'n/a')}]: "
              f"{trust.get('evidence', '-')}")
        tough = stock.get("tough_questions_handling") or {}
        print(f"Tough questions [{tough.get('rating', 'n/a')}] "
              f"({tough.get('qa_stats', 'no counts')}): "
              f"{tough.get('evidence', '-')}")
        growth = stock.get("growth_confidence") or {}
        print(f"Growth confidence [{growth.get('rating', 'n/a')}]: "
              f"{growth.get('evidence', '-')}")
    verdict = result.get("head_to_head_verdict") or {}
    print("\n==== Head to head ====")
    print("Execution and trust: "
          + str(verdict.get("stronger_execution_trust", "-")))
    print("Q&A transparency: " + str(verdict.get("better_qa_transparency", "-")))
    print("Growth conviction: " + str(verdict.get("stronger_growth_conviction", "-")))
    print("Takeaway: " + str(verdict.get("overall_takeaway", "-")))


def _save_comparison(db: sqlite3.Connection, symbol_a: str, symbol_b: str,
                     quarter_a: str | None, quarter_b: str | None,
                     result: dict[str, Any], evidence: dict[str, Any],
                     markdown: str, model: str) -> int:
    cursor = db.execute(
        """INSERT INTO concall_comparisons (symbol_a, symbol_b, quarter_a,
                  quarter_b, comparison_json, evidence_json, summary_markdown,
                  model, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (symbol_a, symbol_b, quarter_a, quarter_b,
         json.dumps(result, ensure_ascii=False),
         json.dumps(evidence, ensure_ascii=False),
         markdown, model, _now_utc()),
    )
    db.commit()
    return int(cursor.lastrowid or 0)


# Public alias, used by the local web app.
save_comparison = _save_comparison


class CompareError(RuntimeError):
    """Raised when a comparison cannot run, with a message for the user."""


def run_compare(db: sqlite3.Connection, symbol_a: str, symbol_b: str,
                quarter: str | None = None, quarters: int = 4,
                model: str = DEFAULT_MODEL) -> dict[str, Any]:
    """Compare two stocks from saved rows and return the result bundle.

    The CLI and the local web app both call this. It writes nothing.
    """
    symbols = [symbol_a.strip().upper(), symbol_b.strip().upper()]
    if not all(symbols):
        raise CompareError("Give two symbols.")
    if symbols[0] == symbols[1]:
        raise CompareError("Give two different symbols.")
    ensure_schema(db)
    dossiers = [_build_stock_dossier(db, symbol, quarter, quarters)
                for symbol in symbols]
    missing = [dossier["symbol"] for dossier in dossiers
               if dossier["overview"] is None]
    if missing:
        lines = []
        for dossier in dossiers:
            if dossier["overview"] is None:
                lines.extend(f"{dossier['symbol']}: {note}"
                             for note in dossier["notes"])
        for symbol in missing:
            lines.append(
                f"Save the inputs for {symbol} first: qa --symbol {symbol} --apply, "
                f"then extract --symbol {symbol} --apply"
            )
        raise CompareError("\n".join(lines))
    payload = _compare_payload(dossiers[0], dossiers[1])
    result = _chat_json(COMPARE_SYSTEM, payload, COMPARE_SCHEMA, model)
    _apply_qa_stats(result, dossiers)
    problems = _verdict_problems(result, symbols[0], symbols[1])
    if problems:
        retry_payload = (
            payload
            + "\n\nYour last answer failed these checks: "
            + "; ".join(problems)
            + ". Answer each verdict field with 2 to 4 sentences and name both "
            + f"{symbols[0]} and {symbols[1]}, using the FACTS numbers."
        )
        result = _chat_json(COMPARE_SYSTEM, retry_payload, COMPARE_SCHEMA, model)
        _apply_qa_stats(result, dossiers)
        problems = _verdict_problems(result, symbols[0], symbols[1])
    markdown = _compare_markdown(result, symbols[0], symbols[1], model,
                                 dossiers[0]["quarter_end"],
                                 dossiers[1]["quarter_end"])
    return {
        "symbol_a": symbols[0],
        "symbol_b": symbols[1],
        "quarter_a": dossiers[0]["quarter_end"],
        "quarter_b": dossiers[1]["quarter_end"],
        "model": model,
        "tokens": {dossier["symbol"]: _dossier_tokens(dossier)
                   for dossier in dossiers},
        "notes": {dossier["symbol"]: dossier["notes"] for dossier in dossiers},
        "result": result,
        "problems": problems,
        "markdown": markdown,
        "dossiers": dossiers,
    }


def cmd_compare(args: argparse.Namespace) -> int:
    db = sqlite3.connect(args.database, timeout=60)
    db.row_factory = sqlite3.Row
    try:
        bundle = run_compare(db, args.symbols[0], args.symbols[1],
                             args.quarter, args.quarters, args.model)
    except CompareError as error:
        for line in str(error).splitlines():
            print(line)
        return 1
    except (RuntimeError, requests.RequestException) as error:
        print(f"compare failed: {error}")
        return 1
    print(f"Comparing {bundle['symbol_a']} ({bundle['quarter_a']}) with "
          f"{bundle['symbol_b']} ({bundle['quarter_b']}) using {args.model}")
    print("Dossier tokens:", bundle["tokens"])
    for symbol, notes in bundle["notes"].items():
        for note in notes:
            print(f"note ({symbol}): {note}")
    if bundle["problems"]:
        print("Verdict is still thin: " + "; ".join(bundle["problems"]))
    _print_compare(bundle["result"], bundle["symbol_a"], bundle["symbol_b"])
    if not args.apply:
        print("\nDry run. Add --apply to write rows.")
        return 0
    row_id = _save_comparison(db, bundle["symbol_a"], bundle["symbol_b"],
                              bundle["quarter_a"], bundle["quarter_b"],
                              bundle["result"],
                              {"stock_a": bundle["dossiers"][0],
                               "stock_b": bundle["dossiers"][1]},
                              bundle["markdown"], args.model)
    print(f"\nSaved as concall_comparisons id={row_id}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=str(DEFAULT_DATABASE))
    sub = parser.add_subparsers(dest="command", required=True)

    qa = sub.add_parser("qa", help="label Q&A pairs as answered/partial/not_answered")
    qa.add_argument("--symbol")
    qa.add_argument("--quarter")
    qa.add_argument("--limit", type=int, default=0)
    qa.add_argument("--redo", action="store_true")
    qa.add_argument("--model", default=DEFAULT_MODEL)
    qa.add_argument("--apply", action="store_true")
    qa.add_argument("--verbose", action="store_true")
    qa.set_defaults(func=cmd_qa)

    extract = sub.add_parser("extract", help="extract commitments, topic stance, and summary")
    extract.add_argument("--symbol")
    extract.add_argument("--quarter")
    extract.add_argument("--limit", type=int, default=0)
    extract.add_argument("--chunk-size", type=int, default=5000)
    extract.add_argument("--model", default=DEFAULT_MODEL)
    extract.add_argument("--apply", action="store_true")
    extract.set_defaults(func=cmd_extract)

    ask = sub.add_parser("ask", help="ask a question about one call transcript")
    ask.add_argument("--symbol", required=True)
    ask.add_argument("--quarter")
    ask.add_argument("--question", required=True)
    ask.add_argument("--top", type=int, default=8)
    ask.add_argument("--context-chars", type=int, default=9000)
    ask.add_argument("--model", default=DEFAULT_MODEL)
    ask.set_defaults(func=cmd_ask)

    dossier = sub.add_parser("dossier", help="print the evidence bundle used by compare")
    dossier.add_argument("--symbols", nargs="+", required=True)
    dossier.add_argument("--quarter")
    dossier.add_argument("--quarters", type=int, default=4)
    dossier.set_defaults(func=cmd_dossier)

    compare = sub.add_parser("compare", help="compare two stocks on execution, Q&A, and growth")
    compare.add_argument("--symbols", nargs=2, required=True,
                         metavar=("SYMBOL_A", "SYMBOL_B"))
    compare.add_argument("--quarter")
    compare.add_argument("--quarters", type=int, default=4)
    compare.add_argument("--model", default=DEFAULT_MODEL)
    compare.add_argument("--apply", action="store_true")
    compare.set_defaults(func=cmd_compare)

    show = sub.add_parser("show", help="print saved labels and extracted items")
    show.add_argument("--symbol", required=True)
    show.add_argument("--limit", type=int, default=10)
    show.set_defaults(func=cmd_show)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
