"""Feedback loop for the database ask path.

Every ask run is saved in ``ask_loop_runs`` with the first SQL, the first
answer (before tuning), the final SQL, and the final answer (after tuning).
Each attempt is saved in ``ask_loop_steps``. Corrected runs are reused as
examples on later questions, so the loop tunes itself over time.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

TUNING_NOTES = [
    "Ask SQL errors are fed back to the model and retried up to 4 times.",
    "A 0-row news query is retried with a hint to search all 3 news tables.",
    "A local UNION ALL fallback searches Trendlyne, Twitter, and Telegram news by text and symbol.",
    "Past corrected runs are shown to the model as SQL style examples.",
]

_SKIP = {
    "news", "latest", "about", "from", "what", "which", "when", "where",
    "this", "that", "with", "have", "does", "did", "tell", "show", "list",
    "stock", "stocks", "company", "companies", "today", "recent",
}


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) >= 4 and w not in _SKIP}


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS ask_loop_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'db',
            model TEXT,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            first_sql TEXT,
            first_error TEXT,
            first_answer TEXT,
            final_sql TEXT,
            final_answer TEXT,
            corrected INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS ask_loop_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            attempt INTEGER NOT NULL,
            origin TEXT NOT NULL,
            sql TEXT,
            error TEXT,
            row_count INTEGER NOT NULL DEFAULT 0,
            answer TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_ask_loop_steps_run "
        "ON ask_loop_steps(run_id)"
    )
    db.commit()


def start_run(db: sqlite3.Connection, question: str, scope: str = "db",
              model: str | None = None) -> int:
    now = _now_utc()
    cur = db.execute(
        "INSERT INTO ask_loop_runs (question, scope, model, status, created_at, "
        "updated_at) VALUES (?,?,?,?,?,?)",
        (question, scope, model, "running", now, now),
    )
    db.commit()
    return int(cur.lastrowid)


def add_step(db: sqlite3.Connection, run_id: int, attempt: int, origin: str,
             sql: str | None = None, error: str | None = None,
             row_count: int = 0, answer: str | None = None) -> None:
    db.execute(
        "INSERT INTO ask_loop_steps (run_id, attempt, origin, sql, error, "
        "row_count, answer, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (run_id, attempt, origin, sql, error, int(row_count or 0), answer,
         _now_utc()),
    )
    db.commit()


def finish_run(db: sqlite3.Connection, run_id: int, **fields: Any) -> None:
    allowed = {
        "status", "attempts", "first_sql", "first_error", "first_answer",
        "final_sql", "final_answer", "corrected", "error",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    updates["updated_at"] = _now_utc()
    if "corrected" in updates:
        updates["corrected"] = 1 if updates["corrected"] else 0
    columns = ", ".join(f"{key}=?" for key in updates)
    db.execute(
        f"UPDATE ask_loop_runs SET {columns} WHERE id=?",
        list(updates.values()) + [run_id],
    )
    db.commit()


def learned_examples(db: sqlite3.Connection, question: str,
                     limit: int = 2) -> list[dict[str, str]]:
    """Return past corrected runs that share keywords with the question."""
    wanted = _keywords(question)
    if not wanted:
        return []
    try:
        rows = db.execute(
            "SELECT question, final_sql FROM ask_loop_runs "
            "WHERE corrected=1 AND final_sql IS NOT NULL "
            "ORDER BY id DESC LIMIT 200"
        ).fetchall()
    except sqlite3.Error:
        return []
    scored: list[tuple[int, str, str]] = []
    for past_question, past_sql in rows:
        overlap = len(wanted & _keywords(past_question))
        if overlap >= 2:
            scored.append((overlap, past_question, past_sql))
    scored.sort(key=lambda item: -item[0])
    return [
        {"question": q, "sql": sql}
        for _, q, sql in scored[:limit]
    ]


def status(db: sqlite3.Connection, limit: int = 50) -> dict[str, Any]:
    """Return summary counts and recent runs for the status page."""
    ensure_schema(db)
    counts: dict[str, int] = {}
    for status_name, count in db.execute(
        "SELECT status, COUNT(*) FROM ask_loop_runs GROUP BY status"
    ).fetchall():
        counts[str(status_name)] = int(count)
    total = sum(counts.values())
    corrected = db.execute(
        "SELECT COUNT(*) FROM ask_loop_runs WHERE corrected=1"
    ).fetchone()[0]
    runs = []
    for row in db.execute(
        "SELECT id, question, scope, model, status, attempts, first_sql, "
        "first_error, first_answer, final_sql, final_answer, corrected, "
        "error, created_at, updated_at FROM ask_loop_runs "
        "ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall():
        run = dict(row)
        run["corrected"] = bool(run.get("corrected"))
        steps = []
        for step in db.execute(
            "SELECT attempt, origin, sql, error, row_count, answer, created_at "
            "FROM ask_loop_steps WHERE run_id=? ORDER BY attempt, id",
            (run["id"],),
        ).fetchall():
            steps.append(dict(step))
        run["steps"] = steps
        runs.append(run)
    return {
        "summary": {
            "total": total,
            "ok": counts.get("ok", 0),
            "corrected": corrected,
            "failed": counts.get("failed", 0),
            "no_data": counts.get("no_data", 0),
            "by_status": counts,
        },
        "tuning": TUNING_NOTES,
        "runs": runs,
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="nse_stock_prices.sqlite3")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    db = sqlite3.connect(args.database, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        data = status(db, args.limit)
    finally:
        db.close()
    print(json.dumps(data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
