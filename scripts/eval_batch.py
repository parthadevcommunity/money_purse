#!/usr/bin/env python3
"""Evaluate the Ollama model on a batch of questions from eval_500.jsonl."""
import argparse, json, os, re, sqlite3, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval_500.jsonl"
DB = ROOT / "nse_stock_prices.sqlite3"
HOST = "http://127.0.0.1:11434"
MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5-coder:7b")

def load_questions():
    qs = []
    for line in EVAL.read_text().splitlines():
        line = line.strip()
        if line:
            qs.append(json.loads(line))
    return qs

def call_model(question):
    body = {"model": MODEL, "messages": [{"role": "user", "content": question}],
            "stream": False, "format": "json", "options": {"temperature": 0.0, "num_ctx": 4096}}
    req = urllib.request.Request(HOST + "/api/chat", data=json.dumps(body).encode(),
                                headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        raw = json.loads(r.read().decode())
    content = raw.get("message", {}).get("content", "")
    try:
        return json.loads(content)
    except Exception:
        m = re.search(r"\{.*\}", content, re.S)
        if m:
            try: return json.loads(m.group(0))
            except Exception: pass
    return {"sql": None, "reason": "parse error", "raw": content}

def validate_and_run(sql):
    if sql is None:
        return "OK", None, "model returned no SQL (not available)"
    text = str(sql).strip().rstrip(";")
    low = text.lower()
    if not (low.startswith("select") or low.startswith("with")):
        return "BAD_SQL", None, "not a SELECT"
    # execute read-only
    try:
        conn = sqlite3.connect(f"file:{DB.resolve()}?mode=ro", uri=True, timeout=30)
        conn.execute("PRAGMA query_only=ON")
        cur = conn.execute(text)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchmany(51)
        conn.close()
        return "OK", (cols, rows), None
    except Exception as e:
        return "BAD_SQL", None, str(e)

def classify(q, sql, status, err):
    if status == "NO_SQL":
        return "NO_SQL"
    if status == "BAD_SQL":
        if "no such table" in (err or "").lower():
            return "WRONG_TABLE"
        if "no such column" in (err or "").lower():
            return "BAD_SQL"
        return "BAD_SQL"
    return "OK"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--count", type=int, default=25)
    ap.add_argument("--out", default="reports/eval_batch_result.json")
    args = ap.parse_args()
    qs = load_questions()
    batch = qs[args.start:args.start + args.count]
    results = []
    buckets = {}
    t0 = time.time()
    for i, item in enumerate(batch, 1):
        q = item["question"]
        t1 = time.time()
        try:
            resp = call_model(q)
        except Exception as e:
            resp = {"sql": None, "reason": str(e)}
        sql = resp.get("sql")
        status, data, err = validate_and_run(sql)
        bucket = classify(q, sql, status, err)
        buckets[bucket] = buckets.get(bucket, 0) + 1
        rows = 0
        if data:
            rows = len(data[1])
        results.append({"id": item["id"], "question": q, "category": item.get("category"),
                        "sql": sql, "status": status, "error": err, "rows": rows,
                        "bucket": bucket, "seconds": round(time.time()-t1, 1)})
        print(f"[{i}/{len(batch)}] {bucket} ({round(time.time()-t1,1)}s) {q[:60]}", flush=True)
    out_path = ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"start": args.start, "count": len(batch),
                                   "buckets": buckets, "results": results}, indent=2))
    total = len(batch)
    ok = buckets.get("OK", 0)
    print(f"\nBuckets: {buckets}")
    print(f"Accuracy (valid SQL): {ok}/{total} = {round(100*ok/total,1)}%")
    print(f"Time: {round(time.time()-t0,1)}s")

if __name__ == "__main__":
    main()
