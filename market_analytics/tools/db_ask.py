"""Ask a free-form question about the SQLite research database.

The tool reads ``docs/llm-data-guide.md`` and the live table schema, asks the
local Ollama model for one read-only SELECT query, runs it in read-only mode,
and then asks the model for a short answer from the returned rows. Every
question is saved in ``db_query_log``.

Usage:
    python3 -m market_analytics.tools.db_ask --question "How many concall transcripts do we have?"
    python3 -m market_analytics.tools.db_ask --question "What is the TCS Q2 FY27 concall summary sentiment?"
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DATABASE = "nse_stock_prices.sqlite3"
DEFAULT_MODEL = "llama3:latest"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
ROOT = Path(__file__).resolve().parents[2]
GUIDE_PATH = ROOT / "docs" / "llm-data-guide.md"
MAX_ROWS = 50


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _chat_json(system: str, user: str, schema: dict[str, Any], model: str,
               host: str = DEFAULT_OLLAMA_HOST) -> dict[str, Any]:
    url = host.rstrip("/") + "/api/chat"
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "format": schema,
        "options": {"temperature": 0, "num_ctx": 8192},
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        raw = json.loads(response.read().decode("utf-8"))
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


SQL_SYSTEM = (
    "You write one read-only SQLite SELECT query to answer the user's question "
    "about a stock research database.\n"
    "Use only the tables and columns listed in the data dictionary. Money is in "
    "INR crore. Timestamps are UTC. Follow the Markdown guide to choose the "
    "table. Do not invent columns, filters, or values.\n"
    "Return JSON only with keys sql and reason.\n"
    "sql: one SELECT statement (or WITH ... SELECT). No semicolons. Always "
    "include LIMIT <= 50.\n"
    "If the question cannot be answered from the listed tables, set sql to null "
    "and reason to 'not available'.\n"
    "Do not use INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH, PRAGMA, "
    "or VACUUM.\n\n"
    "Examples (copy the style, change only names and dates):\n"
    "Q: How many concall transcripts do we have and for which symbols?\n"
    "SQL: SELECT symbol, COUNT(*) AS calls FROM concall_transcripts "
    "WHERE fetch_status='ok' GROUP BY symbol ORDER BY symbol\n"
    "Q: What is the TCS Q2 FY27 concall summary sentiment?\n"
    "SQL: SELECT sentiment, summary, positives_json, negatives_json FROM "
    "concall_summary WHERE symbol='TCS' AND quarter_end='2026-09-30'\n"
    "Q: Which TCS commitments mention margins?\n"
    "SQL: SELECT seq, goal, metric, target_value, target_period, quote FROM "
    "concall_commitments WHERE symbol='TCS' AND quarter_end='2026-09-30' "
    "AND (goal LIKE '%margin%' OR metric LIKE '%margin%')\n"
    "Q: How many rows are in value_financials?\n"
    "SQL: SELECT COUNT(*) AS rows FROM value_financials\n"
    "Q: What is the latest momentum rank for TCS?\n"
    "SQL: SELECT snapshot_date, symbol, rank, score FROM momentum_rank_history "
    "WHERE symbol='TCS' ORDER BY snapshot_date DESC LIMIT 1"
)

SQL_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": ["string", "null"]},
        "reason": {"type": "string"},
    },
    "required": ["sql", "reason"],
}

SUMMARY_SYSTEM = (
    "You answer the user's question using only the SQL result rows provided.\n"
    "If there are no rows, say there is no data. Show numbers with units "
    "(INR crore) when relevant.\n"
    "Keep the answer to 1 to 4 simple sentences. Do not guess beyond the rows."
)

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}

DANGEROUS = {
    "insert", "update", "delete", "drop", "alter", "create", "attach",
    "detach", "pragma", "vacuum", "replace",
}
STOP_WORDS = {
    "the", "and", "for", "that", "this", "with", "what", "did", "does", "was",
    "were", "are", "is", "about", "from", "have", "has", "had", "they", "them",
    "their", "there", "say", "said", "tell", "told", "any", "can", "could", "will",
    "would", "should", "how", "why", "when", "where", "which", "who", "you", "your",
    "many", "much", "give", "show", "list", "please", "table", "rows", "row",
    "in", "on", "at", "to", "of", "a", "an", "or", "be", "by", "as", "it", "its",
    "we", "our", "us", "do", "not", "no", "but", "if", "so", "than", "then",
    "db", "database", "data",
}
MAX_GUIDE_CHARS = 2000
MAX_SCHEMA_CHARS = 3000


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS db_query_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question TEXT NOT NULL,
            sql TEXT,
            row_count INTEGER NOT NULL DEFAULT 0,
            answer TEXT,
            model TEXT NOT NULL,
            asked_at TEXT NOT NULL,
            error TEXT
        );
        """
    )
    db.commit()


def _table_names(db: sqlite3.Connection) -> list[str]:
    return [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()]


def _columns(db: sqlite3.Connection, name: str) -> list[str]:
    return [row[1] for row in db.execute(f'PRAGMA table_info("{name}")').fetchall()]


def _tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if len(word) > 2 and word not in STOP_WORDS:
            tokens.append(word)
    return tokens


def _manifest_grains() -> dict[str, str]:
    path = ROOT / "docs" / "data-manifest.json"
    if not path.exists():
        return {}
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    grains: dict[str, str] = {}
    for item in manifest.get("tables", []):
        table = item.get("table")
        grain = item.get("grain")
        if isinstance(table, str) and isinstance(grain, str):
            grains[table] = grain
    return grains


def _build_context(db: sqlite3.Connection, question: str,
                   max_tables: int = 10) -> tuple[str, list[str]]:
    """Pick the guide lines and tables that match the question keywords."""
    tokens = _tokens(question)
    distinct = list(dict.fromkeys(tokens))
    guide_lines: list[tuple[int, str]] = []
    if GUIDE_PATH.exists():
        for line in GUIDE_PATH.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if len(text) < 20:
                continue
            low = text.lower()
            score = sum(2 for token in distinct if token in low)
            if score > 0:
                guide_lines.append((score, text))
    guide_lines.sort(key=lambda item: -item[0])
    chosen_guide: list[str] = []
    used = 0
    for _, text in guide_lines:
        piece = text[:600]
        if used + len(piece) > MAX_GUIDE_CHARS and chosen_guide:
            break
        chosen_guide.append(piece)
        used += len(piece) + 1

    grains = _manifest_grains()
    table_lines: list[tuple[int, str]] = []
    for name in _table_names(db):
        columns = _columns(db, name)
        name_text = name.replace("_", " ").lower()
        grain_text = grains.get(name, "").lower()
        columns_text = " ".join(columns).lower()
        score = 3 * sum(1 for token in distinct if token in name_text)
        score += sum(1 for token in distinct if token in grain_text)
        score += sum(1 for token in distinct if token in columns_text)
        table_lines.append((score, f"{name}: {', '.join(columns)}  # {grains.get(name, '')}"))
    table_lines.sort(key=lambda item: (-item[0], item[1]))
    chosen_tables: list[str] = []
    table_names: list[str] = []
    used = 0
    for score, line in table_lines:
        if score <= 0:
            continue
        piece = line[:700]
        if used + len(piece) > MAX_SCHEMA_CHARS and chosen_tables:
            break
        chosen_tables.append(piece)
        table_names.append(piece.split(":", 1)[0])
        used += len(piece) + 1
        if len(chosen_tables) >= max_tables:
            break
    if not chosen_tables:
        for name in _table_names(db):
            if any(token in name.replace("_", " ").lower() for token in distinct) \
                    or not distinct:
                chosen_tables.append(f"{name}: {', '.join(_columns(db, name))}")
                table_names.append(name)
    context = (
        "GUIDE EXCERPTS:\n" + ("\n".join(chosen_guide) or "(none)")
        + "\n\nTABLES AND COLUMNS (SQLite):\n" + ("\n".join(chosen_tables) or "(none)")
    )
    return context, table_names


def _validate_sql(sql: Any, known_tables: set[str]) -> tuple[str | None, str | None]:
    if sql is None:
        return None, "model returned no SQL"
    text = str(sql).strip()
    if text.endswith(";"):
        text = text[:-1].strip()
    if not text:
        return None, "empty SQL"
    low = text.lower()
    if not (low.startswith("select") or low.startswith("with")):
        return None, "not a SELECT statement"
    if ";" in text:
        return None, "multiple statements are not allowed"
    for keyword in DANGEROUS:
        if re.search(r"\b" + keyword + r"\b", low):
            return None, f"blocked keyword: {keyword}"
    allowed = set(known_tables)
    if low.startswith("with"):
        for match in re.finditer(r"(?:with|,)\s*([a-z_][\w]*)\s+as\s*\(", low):
            allowed.add(match.group(1))
    for match in re.finditer(r"\b(?:from|join)\s+([a-z_][\w]*)", low):
        table = match.group(1)
        if table not in allowed:
            return None, f"unknown table: {table}"
    limit_match = re.search(r"\blimit\s+(\d+)", low)
    if not limit_match:
        text = text + " LIMIT " + str(MAX_ROWS)
    else:
        count = int(limit_match.group(1))
        if count > MAX_ROWS:
            text = re.sub(r"\blimit\s+\d+", "LIMIT " + str(MAX_ROWS), text,
                          count=1, flags=re.I)
    return text, None


def _execute(db_path: str, sql: str) -> tuple[list[str], list[list[Any]], bool]:
    uri = "file:" + str(Path(db_path).resolve()) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    counter = {"n": 0}

    def progress() -> int:
        counter["n"] += 1
        if counter["n"] > 2_000_000:
            return 1
        return 0

    conn.set_progress_handler(progress, 1000)
    conn.execute("PRAGMA query_only=ON")
    try:
        cursor = conn.execute(sql)
        columns = [desc[0] for desc in cursor.description]
        fetched = cursor.fetchmany(MAX_ROWS + 1)
        truncated = len(fetched) > MAX_ROWS
        rows = [list(row) for row in fetched[:MAX_ROWS]]
        return columns, rows, truncated
    finally:
        conn.close()


def _format_rows(columns: list[str], rows: list[list[Any]]) -> str:
    lines = [" | ".join(columns)]
    for row in rows:
        cells = ["" if value is None else str(value)[:100] for value in row]
        lines.append(" | ".join(cells))
    return "\n".join(lines)


def _cell_for_summary(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    return text[:120] + "..." if len(text) > 120 else text


def ask_question(question: str, database: Any = DEFAULT_DATABASE,
                model: str = DEFAULT_MODEL,
                ollama_host: str = DEFAULT_OLLAMA_HOST) -> dict[str, Any]:
    """Ask one question about the database. Return a result dict."""
    db = sqlite3.connect(str(database), timeout=60)
    db.row_factory = sqlite3.Row
    ensure_schema(db)
    question = question.strip()
    result: dict[str, Any] = {
        "question": question, "sql": None, "row_count": 0,
        "answer": "", "error": None, "rows": [], "columns": [],
        "truncated": False,
    }
    if not question:
        result["error"] = "Question is empty."
        db.close()
        return result
    context, matched_tables = _build_context(db, question)
    known_tables = set(_table_names(db)) | set(matched_tables)
    sql: str | None = None
    error: str | None = None
    previous_sql: str | None = None
    columns: list[str] = []
    rows: list[list[Any]] = []
    truncated = False

    for attempt in range(2):
        if attempt == 0:
            user_prompt = "QUESTION:\n" + question + "\n\nDATA DICTIONARY:\n" + context
        else:
            user_prompt = (
                "QUESTION:\n" + question + "\n\nDATA DICTIONARY:\n" + context
                + "\n\nPREVIOUS SQL:\n" + (previous_sql or "")
                + "\nERROR:\n" + (error or "")
                + "\nWrite a corrected SELECT query."
            )
        try:
            llm = _chat_json(SQL_SYSTEM, user_prompt, SQL_SCHEMA, model,
                             ollama_host)
        except Exception as exc:
            error = str(exc)
            previous_sql = None
            break
        candidate = llm.get("sql")
        previous_sql = candidate if isinstance(candidate, str) else None
        sql, error = _validate_sql(candidate, known_tables)
        if error:
            continue
        try:
            columns, rows, truncated = _execute(str(database), sql)
            error = None
            break
        except Exception as exc:
            error = str(exc)
            continue

    if error:
        result.update({"sql": sql, "error": error})
        db.execute(
            "INSERT INTO db_query_log (question, sql, row_count, answer, model, "
            "asked_at, error) VALUES (?,?,?,?,?,?,?)",
            (question, sql, 0, None, model, _now_utc(), error),
        )
        db.commit()
        db.close()
        return result

    if sql is None:
        reason = "No SQL was produced for this question."
        result.update({"answer": reason})
        db.execute(
            "INSERT INTO db_query_log (question, sql, row_count, answer, model, "
            "asked_at, error) VALUES (?,?,?,?,?,?,?)",
            (question, None, 0, reason, model, _now_utc(), None),
        )
        db.commit()
        db.close()
        return result

    body_lines = [" | ".join(_cell_for_summary(v) for v in row) for row in rows]
    body = "\n".join(body_lines) if body_lines else "(no rows)"
    if truncated:
        body += "\n(showing first " + str(MAX_ROWS) + " of more rows)"
    summary_user = (
        "QUESTION:\n" + question + "\n\nSQL:\n" + sql
        + "\n\nCOLUMNS: " + ", ".join(columns)
        + "\nROWS:\n" + body
    )
    try:
        summary = _chat_json(SUMMARY_SYSTEM, summary_user, SUMMARY_SCHEMA,
                             model, ollama_host)
        answer = str(summary.get("answer") or "").strip() or "No answer."
    except Exception as exc:
        answer = "Could not summarise the rows: " + str(exc)

    result.update({
        "sql": sql, "row_count": len(rows), "answer": answer,
        "rows": rows, "columns": columns, "truncated": truncated,
    })
    db.execute(
        "INSERT INTO db_query_log (question, sql, row_count, answer, model, "
        "asked_at, error) VALUES (?,?,?,?,?,?,?)",
        (question, sql, len(rows), answer, model, _now_utc(), None),
    )
    db.commit()
    db.close()
    return result


def cmd_query(args: argparse.Namespace) -> int:
    try:
        result = ask_question(
            args.question, database=args.database, model=args.model,
            ollama_host=args.ollama_host,
        )
    except Exception as error:  # noqa: BLE001 - report to user
        print(f"Error: {error}")
        return 1
    question = result["question"]
    if result.get("error") and result.get("sql") is None and not result.get("answer"):
        print(f"Q: {question}")
        print(f"Error: {result['error']}")
        return 1
    if result.get("error"):
        print(f"Q: {question}")
        print(f"Error: {result['error']}")
        if result.get("sql"):
            print(f"SQL: {result['sql']}")
        return 1
    sql = result.get("sql")
    if sql is None:
        print(f"Q: {question}")
        print(f"A: {result.get('answer')}")
        return 0
    print(f"Q: {question}")
    print(f"SQL: {sql}")
    rows = result.get("rows") or []
    columns = result.get("columns") or []
    if args.show_rows or len(rows) <= 5:
        print("ROWS:")
        print(_format_rows(columns, rows))
        if result.get("truncated"):
            print("(showing first " + str(MAX_ROWS) + " of more rows)")
    print(f"A: {result.get('answer')}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question about the database.")
    sub = parser.add_subparsers(dest="command", required=True)
    query = sub.add_parser("query", help="ask one question")
    query.add_argument("--question", required=True)
    query.add_argument("--database", default=DEFAULT_DATABASE)
    query.add_argument("--model", default=DEFAULT_MODEL)
    query.add_argument("--ollama-host", default=DEFAULT_OLLAMA_HOST)
    query.add_argument("--show-rows", action="store_true",
                       help="always print the result rows")
    query.set_defaults(func=cmd_query)
    args = parser.parse_args()
    try:
        return args.func(args)
    except (urllib.error.URLError, ConnectionError) as exc:
        print(f"Could not reach Ollama: {exc}")
        print("Start it with: brew services start ollama")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
