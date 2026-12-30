#!/usr/bin/env python3
"""Run questions from eval_500.jsonl through db_ask and save results.

Resumable: already completed question ids are skipped.
"""
import argparse
import fcntl
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval_500.jsonl"
OUT = ROOT / "reports" / "judged_db_results.json"
REFRESH_LOCK = ROOT / "logs" / "daily_refresh_publish.lock"

import sys
sys.path.insert(0, str(ROOT))
from market_analytics.tools.db_ask import ask_question

def load_questions():
    qs = []
    for line in EVAL.read_text().splitlines():
        line = line.strip()
        if line:
            qs.append(json.loads(line))
    return qs

def load_results():
    if OUT.exists():
        try:
            return json.loads(OUT.read_text())
        except json.JSONDecodeError:
            return {"results": []}
    return {"results": []}

def refresh_running() -> bool:
    """True while the daily refresh holds its lock."""
    if not REFRESH_LOCK.exists():
        return False
    try:
        with REFRESH_LOCK.open("r+") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False
    except OSError:
        return False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--count", type=int, default=10)
    ap.add_argument("--ids", type=str, default="",
                    help="Comma-separated question ids to rerun")
    ap.add_argument("--force", action="store_true",
                    help="Rerun questions even if they already have a result")
    args = ap.parse_args()

    qs = load_questions()
    data = load_results()
    done = {r["id"] for r in data.get("results", [])}
    if args.ids:
        by_id = {q["id"]: q for q in qs}
        wanted = [int(x) for x in args.ids.split(",") if x.strip()]
        batch = [by_id[i] for i in wanted if i in by_id
                 and (args.force or i not in done)]
    else:
        batch = [q for q in qs[args.start:args.start + args.count]
                 if args.force or q["id"] not in done]

    for item in batch:
        while refresh_running():
            print("Daily refresh is running. Pausing judge run for 60s...", flush=True)
            time.sleep(60)
        q = item["question"]
        t0 = time.time()
        try:
            r = ask_question(q)
            err = r.get("error")
            sql = r.get("sql")
            ans = r.get("answer", "")
            rc = r.get("row_count", 0)
        except Exception as e:
            err = str(e)
            sql = None
            ans = ""
            rc = 0
        dt = round(time.time() - t0, 1)
        status = "OK" if (sql or ans) and not err else "FAIL"
        rec = {
            "id": item["id"],
            "question": q,
            "category": item.get("category"),
            "status": status,
            "error": err,
            "sql": sql,
            "answer": (ans or "")[:500],
            "rows": rc,
            "seconds": dt,
        }
        # Replace any old result for the same id, then keep id order.
        data["results"] = [r for r in data.get("results", [])
                           if r.get("id") != item["id"]]
        data["results"].append(rec)
        data["results"].sort(key=lambda r: r.get("id", 0))
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        print(f"[{item['id']}] {status} ({dt}s) {q[:60]}", flush=True)

    total = len(data["results"])
    ok = sum(1 for r in data["results"] if r["status"] == "OK")
    print(f"\nProgress: {ok}/{total} OK")

if __name__ == "__main__":
    main()
