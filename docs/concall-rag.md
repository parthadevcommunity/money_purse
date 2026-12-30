# Concall RAG phases

RAG means: find the most relevant transcript parts first, then let the local
LLM answer from those parts with source quotes.

## Phase status (2026-12-30)

Phase 0 - Nifty 500 list and schema: **DONE**
- `index_constituents` table and raw NSE CSV snapshot (`data/raw/nifty500/`).
- Latest snapshot: 2026-12-30, 500 symbols.
- RAG tables: `concall_chunks`, `concall_chunk_fts`,
  `concall_embedding_runs`, `concall_rag_queries`.

Phase 1 - Concall chunking: **DONE for current transcripts**
- Existing 43 transcripts chunked into 1,018 chunks over 13 symbols and
  8 quarters.
- Each chunk keeps symbol, quarter, speaker, role, section, source hash.

Phase 2 - Local embeddings and vector index: **DONE for current transcripts**
- Model: Ollama `nomic-embed-text` (768 dims). No API key.
- ChromaDB index at `data/rag/chroma` (ignored by git, rebuildable).
- FTS5 keyword table `concall_chunk_fts`.

Phase 3 - Retrieval and answer: **DONE for single/few-company questions**
- Hybrid search: SQL metadata filters, FTS5 keyword rank, vector rank.
- `ask` returns answer plus source quotes; unmatched quotes are dropped.
- Web API: `/api/ask?q=...&scope=rag&symbol=TCS`.

Phase 4 - Full Nifty 500 concall loading: **NOT STARTED (kept last)**
- Fetch, parse and embed concalls for the Nifty 500 list.
- Keep existing fetch pacing, raw PDFs, error rows, resume support.

## Commands

```bash
python3 -m market_analytics.tools.concall_rag nifty500 --apply
python3 -m market_analytics.tools.concall_rag build --apply
python3 -m market_analytics.tools.concall_rag status
python3 -m market_analytics.tools.concall_rag search "data centre demand" --symbol TCS
python3 -m market_analytics.tools.concall_rag ask "What did TCS say about demand?" --symbol TCS
```

Use `--quarter YYYY-MM-DD` to filter a quarter. Use `--mode keyword` or
`--mode vector` to test one search path.

## Accuracy test (2026-12-30)

Run the fixed test set on the current 43 transcripts:

```bash
python3 scripts/test_concall_rag.py
python3 scripts/test_concall_rag.py --llm
```

Result on 2026-12-30:
- Retrieval: 23/23 graded cases passed (24 cases; the no-data case is
  checked by the answer test).
- Answers with `qwen3:8b`: 10/10 passed. Cases cover single company,
  multi-company, quarter filter, exact terms and no-data.
- Report: `reports/concall_rag_test.json`.

The test checks source quote verification and expected answer terms.
Fixes from this test: multi-company symbol detection, excerpts around
query terms (not only chunk start), PDF ligature normalization, lexical
reranking for exact query phrases, wider retry after false "not found",
and a stricter direct-answer prompt.

## Limits

- Whole-universe theme questions currently return the best matching chunks,
  not a map-reduce summary per company. Add that after Nifty 500 concalls exist.
- The answer is model output. Check the printed source quotes. In mixed
  chunks, a quote can be an analyst question fragment; confirm that the
  management answer supports the claim.
- The current test set covers only 13 symbols. Run more tests after a
  small Nifty 500 pilot before full loading.
- Full Nifty 500 concall loading is a separate later phase.
