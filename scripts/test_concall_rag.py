#!/usr/bin/env python3
"""Focused retrieval and answer checks for concall RAG.

Runs a fixed question set against the current concall chunks. Retrieval is
fast. Add ``--llm`` to also call the local model and check answer flags,
source quotes, and a few expected words.

    python3 scripts/test_concall_rag.py
    python3 scripts/test_concall_rag.py --llm

Writes ``reports/concall_rag_test.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_analytics.tools.concall_rag import (  # noqa: E402
    DEFAULT_DATABASE,
    answer_question,
    retrieve,
)

OUTPUT = ROOT / "reports" / "concall_rag_test.json"

RETRIEVAL_CASES = [
    {"id": 1, "question": "What did TCS say about hiring plans?", "symbol": "TCS",
     "expect_terms": ["hiring", "hire", "talent"]},
    {"id": 2, "question": "What did TCS say about pricing pressure?", "symbol": "TCS",
     "expect_terms": ["pricing"]},
    {"id": 3, "question": "What did TCS say about capex plans?", "symbol": "TCS",
     "expect_terms": ["capex", "gigawatt", "capacity"]},
    {"id": 4, "question": "What did TCS say about order book?", "symbol": "TCS",
     "expect_terms": ["order book", "order"]},
    {"id": 5, "question": "What did TCS say about attrition?", "symbol": "TCS",
     "expect_terms": ["attrition"]},
    {"id": 6, "question": "What did TCS say about wage hikes?", "symbol": "TCS",
     "expect_terms": ["wage", "salary", "increment"]},
    {"id": 7, "question": "What did TCS say about the BFSI vertical?", "symbol": "TCS",
     "expect_terms": ["bfsi"]},
    {"id": 8, "question": "What did TCS say about GenAI?", "symbol": "TCS",
     "expect_terms": ["genai", "generative ai"]},
    {"id": 9, "question": "What did TCS say about IoT?", "symbol": "TCS",
     "expect_terms": ["iot"]},
    {"id": 10, "question": "What did TCS say about demand?", "symbol": "TCS",
     "expect_terms": ["demand"]},
    {"id": 11, "question": "What did TCS say about demand in Q2 FY27?",
     "symbol": "TCS", "quarter_end": "2026-09-30",
     "expect_terms": ["demand"], "expect_quarter": "2026-09-30"},
    {"id": 12, "question": "What did TCS say about demand in Q3 FY25?",
     "symbol": "TCS", "quarter_end": "2024-12-31",
     "expect_terms": ["demand"], "expect_quarter": "2024-12-31"},
    {"id": 13, "question": "What did RELIANCE say about productivity?",
     "symbol": "RELIANCE", "expect_terms": ["productivity", "production"]},
    {"id": 14, "question": "What did RELIANCE say about wallet share?",
     "symbol": "RELIANCE", "expect_terms": ["wallet share", "wallet"]},
    {"id": 15, "question": "What did RELIANCE say about the pricing environment?",
     "symbol": "RELIANCE", "expect_terms": ["pricing"]},
    {"id": 16, "question": "What did INFY say about hiring plans?", "symbol": "INFY",
     "expect_terms": ["hiring", "hire", "pyramid"]},
    {"id": 17, "question": "What did INFY say about pricing pressure?", "symbol": "INFY",
     "expect_terms": ["pricing"]},
    {"id": 18, "question": "What did INFY say about attrition?", "symbol": "INFY",
     "expect_terms": ["attrition"]},
    {"id": 19, "question": "What did INFY say about wage hikes?", "symbol": "INFY",
     "expect_terms": ["wage", "salary", "increment"]},
    {"id": 20, "question": "What did INFY say about fresher hiring?", "symbol": "INFY",
     "expect_terms": ["fresher", "freshers", "hire", "hiring"]},
    {"id": 21, "question": "What did INFY say about upskilling?",
     "symbol": "INFY", "expect_terms": ["upskill", "training"]},
    {"id": 22, "question": "What did TCS and INFY say about pricing pressure?",
     "expect_terms": ["pricing"], "expect_symbols": ["TCS", "INFY"]},
    {"id": 23, "question": "Which companies talked about AI demand and AI services?",
     "expect_terms": ["ai"], "multi_symbol": True},
    {"id": 24, "question": "What did TCS say about asteroid mining?",
     "symbol": "TCS", "no_data": True},
]

ANSWER_CASES = [
    {"id": 1, "question": "What did TCS say about hiring plans?", "symbol": "TCS",
     "expect_found": True, "answer_any": ["hiring", "hire", "talent", "onboard"]},
    {"id": 2, "question": "What did TCS say about pricing pressure?", "symbol": "TCS",
     "expect_found": True, "answer_any": ["pricing", "stable", "productivity"],
     "quote_any": ["reasonably stable", "pricing model", "significant change",
                   "pricing pressure"]},
    {"id": 3, "question": "What did TCS say about capex plans?", "symbol": "TCS",
     "expect_found": True, "answer_any": ["capex", "gigawatt", "capacity", "1 gw"]},
    {"id": 4, "question": "What did TCS say about IoT?", "symbol": "TCS",
     "expect_found": True, "answer_any": ["iot", "internet of things"]},
    {"id": 5, "question": "What did TCS say about GenAI?", "symbol": "TCS",
     "expect_found": True, "answer_any": ["genai", "generative ai", "ai"]},
    {"id": 6, "question": "What did INFY say about fresher hiring?", "symbol": "INFY",
     "expect_found": True, "answer_any": ["fresher", "20,000", "20000", "hire", "hiring"]},
    {"id": 7, "question": "What did RELIANCE say about wallet share?",
     "symbol": "RELIANCE", "expect_found": True,
     "answer_any": ["wallet", "customer", "share"]},
    {"id": 8, "question": "What did TCS say about demand in Q2 FY27?",
     "symbol": "TCS", "quarter_end": "2026-09-30", "expect_found": True,
     "answer_any": ["demand", "growth", "north america", "recovery"]},
    {"id": 9, "question": "What did TCS and INFY say about pricing pressure?",
     "expect_found": True, "answer_any": ["pricing"],
     "expect_source_symbols": ["TCS", "INFY"]},
    {"id": 10, "question": "What did TCS say about asteroid mining?",
     "symbol": "TCS", "expect_found": False},
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def run_retrieval(database: str) -> dict:
    results = []
    for case in RETRIEVAL_CASES:
        hits = retrieve(
            case["question"], database=database, symbol=case.get("symbol"),
            quarter_end=case.get("quarter_end"), k=6, mode="hybrid",
        )
        texts = " ".join((hit["text"] or "") for hit in hits).lower()
        symbols = sorted({hit["symbol"] for hit in hits})
        quarters = sorted({hit["quarter_end"] for hit in hits})
        if case.get("no_data"):
            passed = None
            reason = "no-data retrieval is checked by the answer test"
        else:
            checks = []
            if case.get("expect_terms"):
                checks.append(any(term.lower() in texts for term in case["expect_terms"]))
            if case.get("expect_quarter"):
                checks.append(quarters == [case["expect_quarter"]])
            if case.get("expect_symbols"):
                checks.append(all(sym in symbols for sym in case["expect_symbols"]))
            if case.get("multi_symbol"):
                checks.append(len(symbols) >= 2)
            passed = bool(hits) and all(checks)
            reason = "ok" if passed else (
                f"checks failed; symbols={symbols} quarters={quarters} "
                f"terms={case.get('expect_terms')}"
            )
        results.append({
            "id": case["id"], "question": case["question"],
            "symbol": case.get("symbol"), "quarter_end": case.get("quarter_end"),
            "passed": passed, "reason": reason,
            "hit_count": len(hits), "hit_symbols": symbols, "hit_quarters": quarters,
            "top": [
                {
                    "chunk_id": hit["id"], "symbol": hit["symbol"],
                    "quarter_end": hit["quarter_end"], "section": hit["section"],
                    "speaker": hit["speaker"], "score": hit["score"],
                    "vector_rank": hit["vector_rank"],
                    "keyword_rank": hit["keyword_rank"],
                    "snippet": " ".join((hit["text"] or "").split())[:260],
                }
                for hit in hits
            ],
        })
    graded = [r for r in results if r["passed"] is not None]
    passed = sum(1 for r in graded if r["passed"])
    return {
        "total": len(results), "graded": len(graded), "passed": passed,
        "failed": len(graded) - passed, "results": results,
    }


def run_answers(database: str) -> dict:
    results = []
    for case in ANSWER_CASES:
        out = answer_question(
            case["question"], database=database, symbol=case.get("symbol"),
            quarter_end=case.get("quarter_end"), k=6, mode="hybrid",
        )
        answer = (out.get("answer") or "").lower()
        sources = out.get("sources") or []
        verified = [s for s in sources if s.get("quote_found")]
        source_symbols = sorted({
            s.get("symbol") for s in sources if s.get("symbol")
        })
        checks: list[tuple[str, bool]] = [
            ("found_flag", bool(out.get("found")) == bool(case["expect_found"])),
            ("no_error", out.get("error") is None),
        ]
        if case["expect_found"]:
            checks.append(("has_answer", bool(out.get("answer"))))
            checks.append(("has_verified_quote", bool(verified)))
            if case.get("answer_any"):
                checks.append((
                    "answer_terms",
                    any(term.lower() in answer for term in case["answer_any"]),
                ))
            if case.get("quote_any"):
                verified_text = " ".join(
                    (item.get("quote") or "").lower() for item in verified
                )
                checks.append((
                    "quote_terms",
                    any(term.lower() in verified_text for term in case["quote_any"]),
                ))
            if case.get("expect_source_symbols"):
                checks.append((
                    "source_symbols",
                    all(sym in source_symbols for sym in case["expect_source_symbols"]),
                ))
        failed = [name for name, ok in checks if not ok]
        results.append({
            "id": case["id"], "question": case["question"],
            "symbol": case.get("symbol"),
            "quarter_end": case.get("quarter_end"),
            "passed": not failed, "failed_checks": failed,
            "found": bool(out.get("found")), "error": out.get("error"),
            "retried_with_k": out.get("retried_with_k"),
            "answer": out.get("answer"), "source_symbols": source_symbols,
            "verified_quotes": [
                {
                    "tag": s.get("tag"), "symbol": s.get("symbol"),
                    "quarter_end": s.get("quarter_end"), "quote": s.get("quote"),
                }
                for s in verified
            ],
            "sources": sources,
            "candidates": out.get("candidates"),
        })
    passed = sum(1 for r in results if r["passed"])
    return {
        "total": len(results), "passed": passed,
        "failed": len(results) - passed, "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=str(DEFAULT_DATABASE))
    parser.add_argument("--llm", action="store_true",
                        help="also run model answer checks")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()

    report = {
        "generated_at_utc": _now(),
        "database": args.database,
        "retrieval": run_retrieval(args.database),
    }
    if args.llm:
        report["answers"] = run_answers(args.database)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")

    retrieval = report["retrieval"]
    print(f"Retrieval: {retrieval['passed']}/{retrieval['graded']} passed"
          f" ({retrieval['total']} cases)")
    for row in retrieval["results"]:
        status = "N/A" if row["passed"] is None else ("PASS" if row["passed"] else "FAIL")
        print(f"  [{status}] R{row['id']}: {row['question']}")
        if row["passed"] is False:
            print(f"        {row['reason']}")
    if "answers" in report:
        answers = report["answers"]
        print(f"Answers: {answers['passed']}/{answers['total']} passed")
        for row in answers["results"]:
            status = "PASS" if row["passed"] else "FAIL"
            print(f"  [{status}] A{row['id']}: {row['question']}")
            print(f"        found={row['found']} sources={row['source_symbols']}"
                  f" checks={row['failed_checks']}")
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
