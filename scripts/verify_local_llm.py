#!/usr/bin/env python3
"""Check that the local Ollama model works for this repo.

Runs four checks and exits 1 if any check fails:

1. The Ollama server answers at ``OLLAMA_HOST``.
2. ``OLLAMA_MODEL`` is pulled.
3. The model returns text for a simple prompt.
4. ``db_ask`` answers two real questions from the SQLite database.

Usage:
    python3 scripts/verify_local_llm.py
    python3 scripts/verify_local_llm.py --model qwen2.5-coder:7b --skip-db
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:8b")
DEFAULT_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")

RESULTS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(("PASS  " if ok else "FAIL  ") + name + " - " + detail)


def get_json(url: str, payload: dict | None = None, timeout: float = 300) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"},
        method="GET" if data is None else "POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def check_server(host: str, model: str) -> None:
    try:
        tags = get_json(host + "/api/tags", timeout=10)
    except Exception as exc:  # noqa: BLE001 - report the reason to the user
        record("server", False, f"no answer at {host} ({exc}). Run 'ollama serve'.")
        return
    names = [item.get("name", "") for item in tags.get("models", [])]
    record("server", True, f"{host} lists {len(names)} model(s)")
    if model in names:
        record("model pulled", True, model)
    else:
        record("model pulled", False, f"{model} is not in {names}. Run scripts/setup_local_llm.sh")


def check_chat(host: str, model: str) -> None:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with the single word OK."}],
        "think": False,
        "stream": False,
        "options": {"temperature": 0, "num_predict": 8},
    }
    try:
        reply = get_json(host + "/api/chat", body)
    except Exception as exc:  # noqa: BLE001
        record("chat", False, str(exc))
        return
    text = (reply.get("message") or {}).get("content", "").strip()
    record("chat", bool(text), f"model said {text[:40]!r}" if text else "empty reply")


def check_db(host: str, model: str) -> None:
    from market_analytics.tools.db_ask import ask_question

    database = ROOT / "nse_stock_prices.sqlite3"
    if not database.exists():
        record("database", False, f"{database.name} is missing")
        return

    simple = ask_question(
        "How many concall transcripts do we have?", database=database,
        model=model, ollama_host=host,
    )
    ok = simple["error"] is None and simple["row_count"] >= 1
    record("ask simple question", ok,
           f"SQL={simple['sql']} rows={simple['row_count']}" if ok else str(simple["error"]))

    which = ask_question(
        "which stock is rank 1 in V2 momentum on the latest date?", database=database,
        model=model, ollama_host=host,
    )
    sql = which["sql"] or ""
    ok = which["error"] is None and which["row_count"] >= 1 and "symbol" in sql.lower()
    record("ask which-stock question", ok,
           f"SQL={sql}" if ok else f"answer={which['answer']!r} error={which['error']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--skip-db", action="store_true",
                        help="Skip the two database questions (no model load, faster)")
    args = parser.parse_args()
    host = args.host.rstrip("/")

    print(f"Model: {args.model}")
    print(f"Host:  {host}")
    print("")
    check_server(host, args.model)
    check_chat(host, args.model)
    if not args.skip_db:
        check_db(host, args.model)

    failed = [name for name, ok, _ in RESULTS if not ok]
    print("")
    if failed:
        print("RESULT: FAILED - " + ", ".join(failed))
        return 1
    print(f"RESULT: OK - {len(RESULTS)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
