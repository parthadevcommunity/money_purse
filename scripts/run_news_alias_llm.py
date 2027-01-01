"""Use the local LLM to generate short-name aliases for companies in
nse_search_index.

Companies are processed in batches of 20 to keep the number of LLM calls
manageable. Resumable: rows whose aliases already contain more than the
symbol are skipped.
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
LOG = ROOT / "logs" / "news_alias_llm.log"
MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
CHAT_URL = HOST + "/api/chat"
BATCH_SIZE = 20


def log(message: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


SYSTEM = (
    "You return JSON with short names for Indian listed companies. "
    "Given a list of 'SYMBOL: Company' lines, for each return 2 to 6 common "
    "short names, brand names, or abbreviations used in Indian financial "
    "news. Examples: 'TCS: Tata Consultancy Services' -> ['TCS', 'Tata "
    "Consultancy']; 'ONE97COMM: One97 Communications' -> ['Paytm']; "
    "'CGPOWER: CG Power and Industrial Solutions' -> ['CG Power']. "
    "Return only names a headline would use. Do not invent. "
    "Output {\"items\": [{\"symbol\": \"...\", \"aliases\": [\"...\"]}]} "
    "with one entry per input."
)


def chat_batch(batch: list[tuple[str, str]]) -> dict[str, list[str]]:
    user = "\n".join(f"{sym}: {comp}" for sym, comp in batch)
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string"},
                        "aliases": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["symbol", "aliases"],
                },
            }
        },
        "required": ["items"],
    }
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user},
        ],
        "format": schema,
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 2048},
    }
    response = requests.post(CHAT_URL, json=payload, timeout=300)
    response.raise_for_status()
    content = response.json().get("message", {}).get("content", "")
    data = json.loads(content)
    result: dict[str, list[str]] = {}
    for item in data.get("items", []):
        sym = str(item.get("symbol", "")).strip().upper()
        als = item.get("aliases", [])
        if sym:
            result[sym] = [a.strip() for a in als if isinstance(a, str) and a.strip()]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--limit", type=int, help="Process only first N companies")
    parser.add_argument("--sleep", type=float, default=1.0)
    args = parser.parse_args()

    db = sqlite3.connect(str(args.database), timeout=60)
    rows = db.execute(
        "SELECT symbol, company, aliases FROM nse_search_index ORDER BY symbol"
    ).fetchall()

    # Filter to unenriched rows.
    pending = []
    for symbol, company, aliases in rows:
        if aliases and aliases.strip() and aliases.strip() != symbol:
            continue
        pending.append((symbol, company or symbol))
    if args.limit:
        pending = pending[: args.limit]

    log(f"Pending companies: {len(pending)}")

    ok = 0
    failed = 0
    for i in range(0, len(pending), BATCH_SIZE):
        batch = pending[i:i + BATCH_SIZE]
        log(f"Batch {i // BATCH_SIZE + 1}: {len(batch)} companies")
        try:
            result = chat_batch(batch)
            for symbol, company in batch:
                als = result.get(symbol.upper(), [])
                merged = [symbol]
                seen = {symbol.lower()}
                for a in als:
                    if a.lower() not in seen:
                        seen.add(a.lower())
                        merged.append(a)
                alias_str = ", ".join(merged)
                db.execute(
                    "UPDATE nse_search_index SET aliases=? WHERE symbol=?",
                    (alias_str, symbol),
                )
                db.commit()
                ok += 1
            log(f"  OK batch ({len(batch)})")
        except Exception as error:  # noqa: BLE001
            log(f"  FAIL batch: {type(error).__name__}: {error}")
            failed += len(batch)
        if args.sleep:
            time.sleep(args.sleep)

    db.close()
    log(f"Finished. OK={ok} FAILED={failed} TOTAL={len(pending)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
