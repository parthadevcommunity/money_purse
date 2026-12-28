#!/usr/bin/env python3
"""Run all questions from docs/stock-market-questions.md through db_ask."""
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MD = ROOT / "docs" / "stock-market-questions.md"
OUT = ROOT / "reports" / "llm_question_test_all.json"
PROG = ROOT / "reports" / "llm_question_test_all.progress"

import sys
sys.path.insert(0, str(ROOT))
from market_analytics.tools.db_ask import ask_question

lines = [l for l in MD.read_text().splitlines() if re.match(r"^\d+\.", l)]
qs = [re.sub(r"^\d+\.\s*", "", l).strip() for l in lines]

# Resume support: skip questions already in the output file.
results = []
done_qs = set()
if OUT.exists():
    try:
        prev = json.loads(OUT.read_text())
        results = prev.get("results", [])
        done_qs = {r["q"] for r in results}
    except Exception:
        results = []
        done_qs = set()
ok = sum(1 for r in results if r.get("status") == "OK")
exc = sum(1 for r in results if r.get("status") == "EXC")
fail = sum(1 for r in results if r.get("status") == "FAIL")
t_start = time.time()
remaining = [q for q in qs if q not in done_qs]
print(f"Resuming: {len(done_qs)} done, {len(remaining)} remaining", flush=True)
for idx, q in enumerate(remaining, 1):
    i = len(done_qs) + idx
    t0 = time.time()
    try:
        r = ask_question(q)
        err = r.get("error")
        sql = r.get("sql")
        ans = r.get("answer", "")
        rc = r.get("row_count", 0)
        status = "OK" if (sql or ans) and not err else "FAIL"
        if status == "OK":
            ok += 1
        else:
            fail += 1
    except Exception as e:
        err = str(e)
        sql = None
        ans = ""
        rc = 0
        status = "EXC"
        exc += 1
    dt = round(time.time() - t0, 1)
    results.append({"q": q, "status": status, "error": err, "sql": sql,
                    "rows": rc, "answer": (ans or "")[:200], "seconds": dt})
    # write progress every 10
    if i % 10 == 0 or i == len(qs):
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"total": len(qs), "done": i, "ok": ok,
                                  "fail": fail, "exc": exc, "results": results},
                                 indent=2, ensure_ascii=False))
        PROG.write_text(f"done {i}/{len(qs)} ok {ok} fail {fail} exc {exc} elapsed {round(time.time()-t_start,1)}s")
    print(f"[{i}/{len(qs)}] {status} ({dt}s) {q[:60]}", flush=True)

OUT.write_text(json.dumps({"total": len(qs), "done": len(qs), "ok": ok,
                          "fail": fail, "exc": exc, "results": results},
                         indent=2, ensure_ascii=False))
PROG.write_text(f"DONE {len(qs)}/{len(qs)} ok {ok} fail {fail} exc {exc}")
print(f"\nOK: {ok}/{len(qs)} FAIL: {fail} EXC: {exc}")
