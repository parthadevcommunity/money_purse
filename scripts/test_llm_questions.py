#!/usr/bin/env python3
"""Run a sample of questions from docs/stock-market-questions.md through db_ask."""
import json
import random
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MD = ROOT / "docs" / "stock-market-questions.md"
OUT = ROOT / "reports" / "llm_question_test.json"

import sys
sys.path.insert(0, str(ROOT))
from market_analytics.tools.db_ask import ask_question

lines = [l for l in MD.read_text().splitlines() if re.match(r"^\d+\.", l)]
qs = [re.sub(r"^\d+\.\s*", "", l).strip() for l in lines]

random.seed(42)
sample = random.sample(qs, 25)

results = []
ok = 0
for i, q in enumerate(sample, 1):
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
    except Exception as e:
        err = str(e)
        sql = None
        ans = ""
        rc = 0
        status = "EXC"
    dt = round(time.time() - t0, 1)
    results.append({"q": q, "status": status, "error": err, "sql": sql,
                    "rows": rc, "answer": ans[:200], "seconds": dt})
    print(f"[{i}/40] {status} ({dt}s) {q[:60]}")

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({"total": len(sample), "ok": ok, "results": results},
                         indent=2, ensure_ascii=False))
print(f"\nOK: {ok}/{len(sample)}")
