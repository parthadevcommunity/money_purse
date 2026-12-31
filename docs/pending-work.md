# Pending Work

Date: 2026-12-31 (IST).

This file lists the work that is still open in the money_purse project.
It includes the code to run and the reason each item is open.

## Phase A - BSE duplicate fix (partial)

Status: data cleaned; code reverted on user request.

- Data: 9,641 BSE rows reduced to 8,047. 143 BSE alerts reduced to 59.
- Code: reverted. Future BSE fetches will create duplicates again unless dedup is re-added.
- Note: the dedup removed rows that shared company, title, and publish time but had different scrip codes.

## Phase B - Daily refresh health

Status: open.

Problem 1: NSE holiday calendar network failure.
- On 2026-12-31 the refresh skipped because `www.nseindia.in` was unreachable.
- Code: `market_analytics/scheduling/daily_refresh_publish.py`, function `get_nse_cash_market_holidays()`.
- The code fails closed on network error. This is safe but blocks the run.
- Fix idea: add a local cached holiday list fallback, or allow a manual override flag.

Problem 2: value pipeline database lock.
- Log: `value_rendered_filing_ingest.py` failed with `sqlite3.OperationalError: database is locked`.
- Code: `market_analytics/value/population_pipeline.py` stage 1 calls `reparse_staged_candidates`.
- Fix applied: SQLite wait timeout raised from 300s to 3600s in `rendered_filing_ingest.py`.
- Fix applied: daily refresh retry waits are now 10, 20, 30, 60 minutes (was 10, 20, 40, 80 seconds).
- Logs now print each wait and retry number.

Commands:
- Check holiday status: `python3 daily_refresh_publish.py --check-only`
- Run full refresh: `python3 daily_refresh_publish.py`
- Run value step only: `python3 -u -m market_analytics.value.population_pipeline --step normalize`

## Phase C - Concall LLM pilot

Status: open. Only TCS and RELIANCE (Q2 FY27) have full labels and summaries.

What it does:
- `concall_ai extract` reads one transcript and writes Q&A labels, commitments, topic stance, and a summary.
- Code: `market_analytics/tools/concall_ai.py`
- Tables: `concall_qa_labels`, `concall_commitments`, `concall_topic_stance`, `concall_summary`.

Pilot steps:
1. Pick 2-3 calls, for example INFY Q2 FY27.
2. Run: `python3 -m market_analytics.tools.concall_ai extract --symbol INFY --quarter 2026-09-30 --apply`
3. Check: quotes match the transcript, labels are fair, summary is correct.
4. If quality is good, batch the rest.

Note: an INFY run was started on 2026-12-31 but was interrupted before it finished.

## Phase D - Concall parsing gaps

Status: open.

Problems:
- YouTube-only transcripts (SBIN, MARUTI, ITC) are not parsed.
- Short cover PDFs (AXISBANK, KOTAKBANK, LT) parse poorly.

Code: `market_analytics/tools/concall_parser.py`
Docs: `docs/concall-parser.md`

Fix idea: add YouTube transcript segmentation and a fallback for short PDFs.

## Phase E - News tagging

Status: open.

Counts still untagged:
- Trendlyne: 86 of 3,177
- Twitter: 189 of 533
- Telegram: 1,555 of 5,305

Code: `market_analytics/tools/news_schema.py`
- `SymbolTagger` matches short names, prefixes, unique first words.
- `retag_untagged()` and `--retag` flag.

Commands:
- Rebuild index: `python3 -m market_analytics.tools.nse_search_index`
- Retag: `python3 -m market_analytics.tools.news_schema --retag`
- Tests: `python3 -m unittest tests.test_news_tags tests.test_news_sort`

## Phase F - Model tuning

Status: open.

Problems:
- The old Modelfile was removed. Tuning is done in the Python prompts.
- The news summary fallback still triggers sometimes.
- The PB date rule still ignores `snapshot_date`.
- Some eval questions still show BAD_SQL.

Code:
- `market_analytics/tools/db_ask.py`
- `market_analytics/tools/concall_ai.py`
- `scripts/eval_batch.py`

Commands:
- Setup: `./scripts/setup_local_llm.sh --build-analyst`
- Verify: `python3 scripts/verify_local_llm.py`

## Phase G - Per-company RAG summary

Status: in progress.

Fix done: added `concall_rag_summary` table, `summarize_company()` map-reduce
function, and `summarize` CLI command in `concall_rag.py`.
Background runner: `scripts/run_concall_rag_summary_all.py`.

Code: `market_analytics/tools/concall_rag.py`
Tables: `concall_chunks`, `concall_chunk_fts`, `concall_rag_summary`

Command: `python3 -m market_analytics.tools.concall_rag summarize --symbol TCS --apply`

## Phase H - Value pipeline

Status: open.

Problems:
- Three weak days stay in review: 2026-11-30, 2026-12-01, 2026-12-02.
- 285 symbols have no filing URL.
- `previous_ttm_net_income` is NULL in all rows.
- Nifty 500 validation and daily scheduling for Value are not wired.

Code:
- `market_analytics/value/promote_value_rows.py`
- `market_analytics/value/publish_value_financials.py`
- `market_analytics/value/population_pipeline.py`

Commands:
- Promote (dry run): `python3 -m market_analytics.value.promote_value_rows`
- Publish financials (dry run): `python3 -m market_analytics.value.publish_value_financials`
- Full pipeline: `python3 -u -m market_analytics.value.population_pipeline --step all`
