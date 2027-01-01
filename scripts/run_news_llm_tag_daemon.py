"""Continuously tag untagged news rows using the local LLM (Ollama).

For each untagged row in trendlyne_news, twitter_news, and telegram_news,
it asks the LLM for NSE symbols. Rows the LLM cannot tag are NOT marked
'NONE'. They stay untagged and are flagged (manual_tag_pending=1) for
manual tagging. Their manual tags, once recorded via
scripts/record_news_tag.py, are stored in news_tag_feedback and fed back
to the LLM as few-shot examples. Runs in a loop: when no untagged rows
remain, it sleeps 5 minutes and retries.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "nse_stock_prices.sqlite3"
LOG = ROOT / "logs" / "news_llm_tag_daemon.log"
MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
CHAT_URL = HOST + "/api/chat"
BATCH_SIZE = 8
SLEEP_EMPTY = 300
SLEEP_BETWEEN = 2
FEEDBACK_LIMIT = 8


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


SYSTEM = (
    "You are a stock symbol tagger for Indian equity markets. Given a news "
    "text, return the NSE-listed stock symbols mentioned or implied. Use "
    "real NSE tickers only (e.g. TCS, INFY, RELIANCE, CGPOWER). Return "
    "JSON {\"items\": [{\"index\": <int>, \"symbols\": [\"...\"]}]}, one "
    "entry per input text, in the same order. If no stock is mentioned, "
    "return an empty list for that item."
)


def ensure_schema(db: sqlite3.Connection) -> None:
    for table in ("trendlyne_news", "twitter_news", "telegram_news"):
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
        if "manual_tag_pending" not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN manual_tag_pending INTEGER NOT NULL DEFAULT 0")
    db.execute(
        """CREATE TABLE IF NOT EXISTS news_tag_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            table_name TEXT NOT NULL,
            post_id TEXT NOT NULL,
            text TEXT,
            symbols TEXT NOT NULL,
            source TEXT DEFAULT 'manual',
            created_at TEXT NOT NULL
        )"""
    )
    db.commit()


def migrate_none_rows(db: sqlite3.Connection) -> int:
    total = 0
    for table in ("trendlyne_news", "twitter_news", "telegram_news"):
        cur = db.execute(
            f"UPDATE {table} SET symbols=NULL, manual_tag_pending=1 "
            f"WHERE symbols='NONE'"
        )
        total += cur.rowcount
    db.commit()
    return total


def known_symbols(db: sqlite3.Connection) -> set[str]:
    try:
        return {r[0] for r in db.execute("SELECT symbol FROM nse_search_index").fetchall()}
    except sqlite3.Error:
        return set()


def text_expr(table: str) -> str:
    if table == "trendlyne_news":
        return "COALESCE(title,'') || ' ' || COALESCE(content,'')"
    return "COALESCE(text,'')"


def fetch_untagged(db: sqlite3.Connection, table: str, n: int) -> list[tuple]:
    sql = (
        f"SELECT post_id, {text_expr(table)} FROM {table} "
        f"WHERE (symbols IS NULL OR trim(symbols)='') "
        f"AND (manual_tag_pending IS NULL OR manual_tag_pending=0) "
        f"LIMIT ?"
    )
    return db.execute(sql, (n,)).fetchall()


def load_feedback(db: sqlite3.Connection, limit: int = FEEDBACK_LIMIT) -> list[tuple[str, str]]:
    try:
        rows = db.execute(
            "SELECT text, symbols FROM news_tag_feedback ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    except sqlite3.Error:
        return []
    return [(r[0] or "", r[1] or "") for r in rows]


def build_system(feedback: list[tuple[str, str]]) -> str:
    base = SYSTEM
    if not feedback:
        return base
    examples = "\n".join(
        f"Example text: {t[:200]}\nExample symbols: {s}" for t, s in feedback
    )
    return base + "\n\nLearn from these manual corrections:\n" + examples


def chat_batch(texts: list[str], symbols_set: set[str], system_prompt: str) -> list[list[str]]:
    user = "\n".join(f"{i}. {t[:500]}" for i, t in enumerate(texts))
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {"type": "integer"},
                        "symbols": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["index", "symbols"],
                },
            }
        },
        "required": ["items"],
    }
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user},
        ],
        "format": schema,
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 1024},
    }
    response = requests.post(CHAT_URL, json=payload, timeout=300)
    response.raise_for_status()
    content = response.json().get("message", {}).get("content", "")
    data = json.loads(content)
    result: list[list[str]] = [[] for _ in texts]
    for item in data.get("items", []):
        idx = item.get("index")
        if isinstance(idx, int) and 0 <= idx < len(texts):
            syms = []
            for s in item.get("symbols", []):
                s = str(s).strip().upper()
                if s and s in symbols_set:
                    syms.append(s)
            result[idx] = syms
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--once", action="store_true", help="Run one pass then exit")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database), timeout=60)
    ensure_schema(db)
    migrated = migrate_none_rows(db)
    if migrated:
        log(f"Migrated {migrated} 'NONE' rows to untagged + manual_tag_pending")
    symbols_set = known_symbols(db)

    pass_count = 0
    while True:
        pass_count += 1
        total_tagged = 0
        total_flagged = 0
        feedback = load_feedback(db)
        system_prompt = build_system(feedback)
        for table in ("trendlyne_news", "twitter_news", "telegram_news"):
            while True:
                rows = fetch_untagged(db, table, args.batch_size)
                if not rows:
                    break
                ids = [r[0] for r in rows]
                texts = [r[1] or "" for r in rows]
                try:
                    tagged = chat_batch(texts, symbols_set, system_prompt)
                except Exception as error:  # noqa: BLE001
                    log(f"{table} batch failed: {type(error).__name__}: {error}")
                    time.sleep(5)
                    break
                for pid, syms in zip(ids, tagged):
                    if syms:
                        db.execute(
                            f"UPDATE {table} SET symbols=?, manual_tag_pending=0 WHERE post_id=?",
                            (",".join(sorted(set(syms))), pid),
                        )
                        total_tagged += 1
                    else:
                        db.execute(
                            f"UPDATE {table} SET manual_tag_pending=1 WHERE post_id=?",
                            (pid,),
                        )
                        total_flagged += 1
                    db.commit()
                log(f"{table}: tagged {sum(1 for t in tagged if t)}/{len(rows)} in batch, flagged {sum(1 for t in tagged if not t)}")
                time.sleep(SLEEP_BETWEEN)

        log(f"Pass {pass_count}: tagged {total_tagged} rows, flagged {total_flagged} for manual review")
        if args.once:
            break
        if total_tagged == 0 and total_flagged == 0:
            log(f"No untagged rows found. Sleeping {SLEEP_EMPTY}s.")
            time.sleep(SLEEP_EMPTY)
        else:
            time.sleep(10)

    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
