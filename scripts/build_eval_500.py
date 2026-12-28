#!/usr/bin/env python3
import json, re
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
MD = ROOT / "docs" / "stock-market-questions.md"
OUT = ROOT / "eval_500.jsonl"

def category(q):
    low = q.lower()
    if any(w in low for w in ["concall", "tone", "commitment", "qa pair", "summary", "sentiment", "stance", "guidance", "margin", "hiring", "pricing", "vertical", "said about", "mention"]):
        return "concall"
    if any(w in low for w in ["revenue", "pat", "ebitda", "eps", "debt", "quarterly", "result"]):
        return "financial"
    if any(w in low for w in ["momentum", "rank", "return", "price trend", "relative strength", "percentile"]):
        return "momentum"
    if any(w in low for w in ["value", "pe", "pb", "roe", "roce"]):
        return "value"
    if any(w in low for w in ["news", "alert"]):
        return "news"
    return "general"

lines = [l for l in MD.read_text().splitlines() if re.match(r"^\d+\.", l)]
qs = [re.sub(r"^\d+\.\s*", "", l).strip() for l in lines]
assert len(qs) == 500, len(qs)

with OUT.open("w") as f:
    for i, q in enumerate(qs, 1):
        obj = {"id": i, "question": q, "category": category(q)}
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
print("wrote", len(qs), "lines to", OUT)
